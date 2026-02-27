"""
EDS Config Tool – FastAPI server.

Exposes two API endpoints:
  POST /api/parse-eds       Upload an .eds file; returns parsed object dict.
  POST /api/generate-yaml   Accept a JSON config payload; returns sdo_config.yaml.

The single-page frontend is served from index.html in the same directory.

Usage
-----
    cd config/eds_config_tool
    uvicorn app:app --host 0.0.0.0 --port 8888 --reload

Then open  http://localhost:8888  in your browser.
"""

from __future__ import annotations

import io
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware

# Allow running directly from this directory
sys.path.insert(0, str(Path(__file__).parent))
from eds_parser import parse_eds  # noqa: E402

# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="EDS Config Tool",
    description="Generate sdo_config.yaml from a CANopen EDS file.",
    version="1.0.0",
)


class _LogMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        t0 = time.monotonic()
        print(f"[REQUEST]  {request.method} {request.url}", flush=True)
        response = await call_next(request)
        ms = (time.monotonic() - t0) * 1000
        print(f"[RESPONSE] {request.method} {request.url.path} -> {response.status_code} ({ms:.1f} ms)", flush=True)
        return response


app.add_middleware(_LogMiddleware)

_THIS_DIR = Path(__file__).parent


# ---------------------------------------------------------------------------
# Serve the SPA
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
@app.get("/index.html", response_class=HTMLResponse)
async def root() -> HTMLResponse:
    html_path = _THIS_DIR / "index.html"
    if not html_path.exists():
        raise HTTPException(status_code=500, detail="index.html not found")
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# EDS parsing endpoint
# ---------------------------------------------------------------------------

@app.post("/api/parse-eds")
async def parse_eds_endpoint(file: UploadFile = File(...)) -> dict:
    """Upload an .eds file and receive the parsed object dictionary as JSON."""
    if not (file.filename or "").lower().endswith(".eds"):
        raise HTTPException(status_code=400, detail="File must have a .eds extension.")

    raw = await file.read()
    try:
        text = raw.decode("utf-8", errors="replace")
        return parse_eds(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected parse error: {exc}") from exc


# ---------------------------------------------------------------------------
# YAML parsing endpoint
# ---------------------------------------------------------------------------

@app.post("/api/parse-yaml")
async def parse_yaml_endpoint(file: UploadFile = File(...)) -> dict:
    """Upload an existing sdo_config.yaml and receive its contents as JSON."""
    fname = (file.filename or "").lower()
    if not (fname.endswith(".yaml") or fname.endswith(".yml")):
        raise HTTPException(status_code=400, detail="File must have a .yaml or .yml extension.")

    raw = await file.read()
    try:
        text = raw.decode("utf-8", errors="replace")
        config = yaml.safe_load(text)
        if not isinstance(config, dict):
            raise ValueError("YAML root must be a mapping.")
        return config
    except yaml.YAMLError as exc:
        raise HTTPException(status_code=400, detail=f"YAML parse error: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {exc}") from exc


# ---------------------------------------------------------------------------
# Pydantic models – mirror of sdo_config.yaml schema
# ---------------------------------------------------------------------------

class BitDecomposeModel(BaseModel):
    bit: int
    num_bits: int = 1
    name: str
    description: str = ""
    values: Dict[str, float] = {"0": 0, "1": 1}
    factor: float = 1.0


class SDOOperationModel(BaseModel):
    name: str
    index: int
    subindex: int
    operation: str          # "read" | "write"
    data_type: str
    size: int
    description: str = ""
    poll_interval: float = 1.0
    log_enabled: bool = True
    category: str = ""
    unit: str = ""
    scale: Optional[float] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    default_value: Optional[Any] = None
    log_group: str = ""
    data_decompose: List[BitDecomposeModel] = []


class NodeModel(BaseModel):
    node_id: int = 1
    name: str = "BMS_Controller"
    device_category: str = "Battery Management System"
    sdo_timeout: float = 1.0
    sdo_operations: List[SDOOperationModel] = []


class CanInterfaceModel(BaseModel):
    interface: str = "pcan"
    channel: str = "PCAN_USBBUS1"
    bitrate: int = 500000


class LoggingModel(BaseModel):
    enabled: bool = True
    file_path: str = "logs/canopen_data.log"
    format: str = "csv"
    buffer_size: int = 100
    flush_interval: float = 5.0


class ConfigRequest(BaseModel):
    can_interface: CanInterfaceModel
    min_sdo_interval: float = 0.015
    nodes: List[NodeModel]
    logging: LoggingModel


# ---------------------------------------------------------------------------
# YAML generation endpoint
# ---------------------------------------------------------------------------

@app.post("/api/generate-yaml", response_class=PlainTextResponse)
async def generate_yaml_endpoint(config: ConfigRequest) -> PlainTextResponse:
    """Convert the JSON config payload to a sdo_config.yaml file."""
    try:
        yaml_dict = _build_yaml_dict(config)
        yaml_str = _dump_yaml(yaml_dict)
        return PlainTextResponse(
            content=yaml_str,
            headers={"Content-Disposition": 'attachment; filename="sdo_config.yaml"'},
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"YAML generation error: {exc}") from exc


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _build_yaml_dict(config: ConfigRequest) -> dict:
    """Translate a ConfigRequest into a plain Python dict ready for yaml.dump."""
    result: dict = {
        "can_interface": {
            "interface": config.can_interface.interface,
            "channel":   config.can_interface.channel,
            "bitrate":   config.can_interface.bitrate,
        },
        "min_sdo_interval": config.min_sdo_interval,
        "nodes": [],
        "logging": {
            "enabled":        config.logging.enabled,
            "file_path":      config.logging.file_path,
            "format":         config.logging.format,
            "buffer_size":    config.logging.buffer_size,
            "flush_interval": config.logging.flush_interval,
        },
    }

    for node in config.nodes:
        node_dict: dict = {
            "node_id":         node.node_id,
            "name":            node.name,
            "device_category": node.device_category,
            "sdo_timeout":     node.sdo_timeout,
            "sdo_operations":  [],
        }

        for op in node.sdo_operations:
            op_dict: dict = {
                "name":        op.name,
                "index":       op.index,
                "subindex":    op.subindex,
                "operation":   op.operation,
                "data_type":   op.data_type,
                "size":        op.size,
                "description": op.description,
                "log_enabled": op.log_enabled,
                "category":    op.category,
            }

            if op.operation == "read":
                op_dict["poll_interval"] = op.poll_interval

            if op.unit:
                op_dict["unit"] = op.unit

            if op.scale is not None and op.scale != 1.0:
                op_dict["scale"] = op.scale

            if op.min_value is not None:
                op_dict["min_value"] = op.min_value

            if op.max_value is not None:
                op_dict["max_value"] = op.max_value

            if op.operation == "write" and op.default_value is not None:
                op_dict["default_value"] = op.default_value

            if op.log_group:
                op_dict["log_group"] = op.log_group

            if op.data_decompose:
                op_dict["data_decompose"] = []
                for bd in op.data_decompose:
                    bd_dict: dict = {
                        "bit":         bd.bit,
                        "name":        bd.name,
                        "description": bd.description,
                        "values":      {int(k): v for k, v in bd.values.items()},
                        "factor":      bd.factor,
                    }
                    if bd.num_bits > 1:
                        bd_dict["num_bits"] = bd.num_bits
                    op_dict["data_decompose"].append(bd_dict)

            node_dict["sdo_operations"].append(op_dict)

        result["nodes"].append(node_dict)

    return result


def _dump_yaml(data: dict) -> str:
    """Dump dict to YAML string with a header comment."""
    header = (
        "# CANopen SDO Client Configuration\n"
        "# Generated by EDS Config Tool\n"
        "#\n"
    )
    body = yaml.dump(
        data,
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
        indent=2,
        width=120,
    )
    return header + body


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="0.0.0.0", port=8888, reload=True)
