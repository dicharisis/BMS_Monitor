"""
FastAPI Web Server for BMS Monitor.
Provides REST API and WebSocket endpoints for real-time data visualization.
"""

import asyncio
import json
import logging
from typing import Dict, List, Optional, Set
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uvicorn

from .data_store import DataStore, SDOValue, data_store

logger = logging.getLogger(__name__)


class WriteValueRequest(BaseModel):
    """Request model for writing a value."""
    node_id: int
    name: str
    value: float | int | str


class WebServer:
    """FastAPI-based web server with WebSocket support."""

    def __init__(self, store: DataStore = None, canopen_client=None,
                 host: str = "0.0.0.0", port: int = 8080):
        self.store = store or data_store
        self.canopen_client = canopen_client
        self.host = host
        self.port = port
        self.app = FastAPI(
            title="BMS Monitor",
            description="Battery Management System Monitor with CANopen SDO Client",
            version="1.0.0"
        )
        self._websocket_clients: Set[WebSocket] = set()
        self._broadcast_task: Optional[asyncio.Task] = None

        self._setup_routes()
        self._setup_middleware()
        self._setup_static_files()

        # Subscribe to data store updates
        self.store.subscribe(self._on_value_update)

    def _setup_middleware(self):
        """Configure CORS middleware."""
        self.app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    def _setup_static_files(self):
        """Mount static files directory."""
        static_dir = Path(__file__).parent.parent / "static"
        templates_dir = Path(__file__).parent.parent / "templates"

        if static_dir.exists():
            self.app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    def _setup_routes(self):
        """Set up API routes."""

        @self.app.get("/", response_class=HTMLResponse)
        async def get_index():
            """Serve the main HTML page."""
            template_path = Path(__file__).parent.parent / "templates" / "index.html"
            if template_path.exists():
                return FileResponse(template_path)
            return HTMLResponse("<h1>BMS Monitor - Template not found</h1>")

        @self.app.get("/api/status")
        async def get_status():
            """Get system status."""
            return {
                "status": "running",
                "canopen_connected": self.canopen_client.is_running() if self.canopen_client else False,
                "timestamp": datetime.now().isoformat(),
                "websocket_clients": len(self._websocket_clients),
            }

        @self.app.get("/api/nodes")
        async def get_nodes():
            """Get all configured nodes."""
            return {"nodes": self.store.get_all_values()}

        @self.app.get("/api/nodes/{node_id}")
        async def get_node(node_id: int):
            """Get data for a specific node."""
            data = self.store.get_all_values(node_id)
            if not data:
                raise HTTPException(status_code=404, detail=f"Node {node_id} not found")
            return data

        @self.app.get("/api/nodes/{node_id}/values/{name}")
        async def get_value(node_id: int, name: str):
            """Get a specific SDO value."""
            value = self.store.get_value(node_id, name)
            if not value:
                raise HTTPException(status_code=404, detail=f"Value {name} not found")
            return value.to_dict()

        @self.app.get("/api/nodes/{node_id}/values/{name}/history")
        async def get_value_history(
            node_id: int,
            name: str,
            limit: int = Query(default=100, ge=1, le=1000)
        ):
            """Get history for a specific SDO value."""
            history = self.store.get_history(node_id, name, limit)
            return {
                "node_id": node_id,
                "name": name,
                "history": [
                    {"timestamp": ts.isoformat(), "value": val}
                    for ts, val in history
                ]
            }

        @self.app.post("/api/write")
        async def write_value(request: WriteValueRequest):
            """Write a value to an SDO."""
            if not self.canopen_client:
                raise HTTPException(status_code=503, detail="CANopen client not available")

            # Validate that this is a write operation
            sdo_value = self.store.get_value(request.node_id, request.name)
            if not sdo_value:
                raise HTTPException(status_code=404, detail=f"Value {request.name} not found")
            if sdo_value.operation != "write":
                raise HTTPException(status_code=400, detail=f"Value {request.name} is not writable")

            # Queue the write operation
            self.canopen_client.queue_write(request.node_id, request.name, request.value)

            return {
                "status": "queued",
                "node_id": request.node_id,
                "name": request.name,
                "value": request.value
            }

        @self.app.get("/api/categories")
        async def get_categories():
            """Get all categories and their tab groupings, per node."""
            categories = self.store.get_categories()
            # One tab per category - new categories auto-integrate
            tabs = []
            for i, cat in enumerate(categories):
                tabs.append({
                    "tab_index": i,
                    "tab_label": cat,
                    "categories": [cat],
                })

            # Build per-node categories/tabs
            per_node = {}
            for nid in self.store.get_nodes():
                node_cats = self.store.get_categories(node_id=nid)
                node_tabs = []
                for i, cat in enumerate(node_cats):
                    node_tabs.append({
                        "tab_index": i,
                        "tab_label": cat,
                        "categories": [cat],
                    })
                per_node[nid] = {
                    "categories": node_cats,
                    "tabs": node_tabs,
                }

            return {"categories": categories, "tabs": tabs, "per_node": per_node}

        @self.app.get("/api/nodes/{node_id}/categories")
        async def get_node_categories(node_id: int):
            """Get values grouped by category for a node."""
            by_category = self.store.get_values_by_category(node_id)
            if not by_category:
                raise HTTPException(status_code=404, detail=f"Node {node_id} not found")
            return {"node_id": node_id, "categories": by_category}

        @self.app.get("/api/config")
        async def get_config():
            """Get current configuration summary."""
            nodes_data = self.store.get_all_values()
            config_summary = []
            for node_id, node_data in nodes_data.items():
                node_summary = {
                    "node_id": node_id,
                    "name": node_data.get("name", ""),
                    "read_values": [],
                    "write_values": [],
                }
                for name, value_data in node_data.get("values", {}).items():
                    value_summary = {
                        "name": name,
                        "index": value_data.get("index"),
                        "subindex": value_data.get("subindex"),
                        "description": value_data.get("description"),
                        "unit": value_data.get("unit", ""),
                        "poll_interval": value_data.get("poll_interval"),
                        "category": value_data.get("category", ""),
                    }
                    if value_data.get("operation") == "read":
                        node_summary["read_values"].append(value_summary)
                    else:
                        node_summary["write_values"].append(value_summary)
                config_summary.append(node_summary)
            return {"configuration": config_summary}

        @self.app.websocket("/ws")
        async def websocket_endpoint(websocket: WebSocket):
            """WebSocket endpoint for real-time updates."""
            await websocket.accept()
            self._websocket_clients.add(websocket)
            logger.info(f"WebSocket client connected. Total: {len(self._websocket_clients)}")

            try:
                # Send initial data including categories and node info
                categories = self.store.get_categories()
                tabs = []
                for i, cat in enumerate(categories):
                    tabs.append({
                        "tab_index": i,
                        "tab_label": cat,
                        "categories": [cat],
                    })

                # Build node info list for device category display
                # and per-node categories/tabs
                nodes_info = []
                per_node = {}
                for nid in self.store.get_nodes():
                    node = self.store.get_node(nid)
                    if node:
                        nodes_info.append({
                            "node_id": node.node_id,
                            "name": node.name,
                            "device_category": node.device_category,
                        })
                        node_cats = self.store.get_categories(node_id=nid)
                        node_tabs = []
                        for i, cat in enumerate(node_cats):
                            node_tabs.append({
                                "tab_index": i,
                                "tab_label": cat,
                                "categories": [cat],
                            })
                        per_node[nid] = {
                            "categories": node_cats,
                            "tabs": node_tabs,
                        }

                initial_data = {
                    "type": "initial",
                    "data": self.store.get_all_values(),
                    "categories": categories,
                    "tabs": tabs,
                    "nodes_info": nodes_info,
                    "per_node": per_node,
                    "timestamp": datetime.now().isoformat()
                }
                await websocket.send_json(initial_data)

                # Keep connection alive and handle incoming messages
                while True:
                    try:
                        message = await asyncio.wait_for(
                            websocket.receive_text(),
                            timeout=30.0
                        )
                        # Handle incoming messages (e.g., write requests)
                        await self._handle_websocket_message(websocket, message)
                    except asyncio.TimeoutError:
                        # Send ping to keep connection alive
                        await websocket.send_json({"type": "ping"})

            except WebSocketDisconnect:
                logger.info("WebSocket client disconnected")
            except Exception as e:
                logger.error(f"WebSocket error: {e}")
            finally:
                self._websocket_clients.discard(websocket)
                logger.info(f"WebSocket client removed. Total: {len(self._websocket_clients)}")

    async def _handle_websocket_message(self, websocket: WebSocket, message: str):
        """Handle incoming WebSocket message."""
        try:
            data = json.loads(message)
            msg_type = data.get("type")

            if msg_type == "write":
                # Handle write request
                if self.canopen_client:
                    self.canopen_client.queue_write(
                        data["node_id"],
                        data["name"],
                        data["value"]
                    )
                    await websocket.send_json({
                        "type": "write_ack",
                        "status": "queued",
                        "node_id": data["node_id"],
                        "name": data["name"]
                    })
            elif msg_type == "subscribe":
                # Client wants to subscribe to specific values
                pass  # All clients receive all updates for now
            elif msg_type == "pong":
                pass  # Pong response, connection is alive

        except json.JSONDecodeError:
            logger.warning(f"Invalid JSON message received: {message}")
        except Exception as e:
            logger.error(f"Error handling WebSocket message: {e}")

    def _on_value_update(self, node_id: int, name: str, sdo_value: SDOValue):
        """Callback for data store value updates."""
        # Schedule broadcast to WebSocket clients
        asyncio.create_task(self._broadcast_update(node_id, name, sdo_value))

    async def _broadcast_update(self, node_id: int, name: str, sdo_value: SDOValue):
        """Broadcast value update to all WebSocket clients."""
        if not self._websocket_clients:
            return

        message = {
            "type": "update",
            "node_id": node_id,
            "name": name,
            "data": sdo_value.to_dict(),
            "timestamp": datetime.now().isoformat()
        }

        disconnected = set()
        for client in self._websocket_clients:
            try:
                await client.send_json(message)
            except Exception:
                disconnected.add(client)

        # Remove disconnected clients
        self._websocket_clients -= disconnected

    async def start_periodic_broadcast(self):
        """Start periodic full data broadcast."""
        while True:
            await asyncio.sleep(5)  # Broadcast full state every 5 seconds
            if self._websocket_clients:
                message = {
                    "type": "full_update",
                    "data": self.store.get_all_values(),
                    "timestamp": datetime.now().isoformat()
                }
                disconnected = set()
                for client in self._websocket_clients:
                    try:
                        await client.send_json(message)
                    except Exception:
                        disconnected.add(client)
                self._websocket_clients -= disconnected

    def set_canopen_client(self, client):
        """Set the CANopen client reference."""
        self.canopen_client = client

    def run(self):
        """Run the web server (blocking)."""
        uvicorn.run(self.app, host=self.host, port=self.port)

    async def run_async(self):
        """Run the web server asynchronously."""
        config = uvicorn.Config(self.app, host=self.host, port=self.port)
        server = uvicorn.Server(config)
        await server.serve()
