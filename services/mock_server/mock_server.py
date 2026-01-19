"""
Mock Server for Postman Collections.

Automatically creates mock API endpoints from a Postman collection,
enabling test execution without a real backend service.

Usage:
    python -m services.mock_server.mock_server --collection path/to/collection.json --port 8080
    
    Or programmatically:
        from services.mock_server.mock_server import create_mock_app
        app = create_mock_app("path/to/collection.json")
"""
import json
import re
import logging
from pathlib import Path
from typing import Dict, Any, Optional, List
from urllib.parse import urlparse

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse
import uvicorn

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def parse_postman_for_mocking(file_path: str) -> Dict[str, Any]:
    """
    Parse Postman collection and extract endpoint definitions for mocking.
    
    Returns:
        Dict with 'title', 'endpoints' list containing path, method, sample_request, sample_response
    """
    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    
    info = data.get('info', {})
    collection_name = info.get('name', 'Mock API')
    
    endpoints = []
    
    def extract_path_from_url(url_obj) -> str:
        """Extract just the path portion from a Postman URL object."""
        if isinstance(url_obj, str):
            parsed = urlparse(url_obj)
            return parsed.path or '/'
        elif isinstance(url_obj, dict):
            # Postman stores path as array
            path_parts = url_obj.get('path', [])
            if path_parts:
                return '/' + '/'.join(path_parts)
            # Fallback to raw URL
            raw = url_obj.get('raw', '')
            if raw:
                parsed = urlparse(raw)
                return parsed.path or '/'
        return '/'
    
    def extract_items(items_list: List[Any], folder_name: str = ''):
        for item in items_list:
            if 'item' in item:  # Folder
                folder = item.get('name', '')
                extract_items(item['item'], folder)
            elif 'request' in item:  # Request
                req = item['request']
                
                path = extract_path_from_url(req.get('url', {}))
                method = req.get('method', 'GET').upper()
                
                # Parse request body
                sample_request = None
                if req.get('body'):
                    mode = req['body'].get('mode')
                    if mode == 'raw':
                        raw_body = req['body'].get('raw', '')
                        try:
                            sample_request = json.loads(raw_body)
                        except json.JSONDecodeError:
                            sample_request = raw_body
                
                # Check for saved responses in Postman
                sample_response = None
                responses = item.get('response', [])
                if responses:
                    # Use first response as sample
                    first_resp = responses[0]
                    resp_body = first_resp.get('body', '')
                    try:
                        sample_response = json.loads(resp_body)
                    except (json.JSONDecodeError, TypeError):
                        sample_response = None
                
                endpoints.append({
                    'name': item.get('name', 'Untitled'),
                    'folder': folder_name,
                    'path': path,
                    'method': method,
                    'sample_request': sample_request,
                    'sample_response': sample_response,
                })
    
    extract_items(data.get('item', []))
    
    return {
        'title': collection_name,
        'endpoints': endpoints
    }


def determine_mock_status_code(endpoint: Dict[str, Any], request_body: Any = None, headers: Dict[str, str] = None) -> int:
    """
    Determine the appropriate HTTP status code based on request body and headers.
    
    Handles common error scenarios:
    - Invalid/missing Authorization header -> 401
    - Empty/None body for POST -> 400
    - Missing required fields -> 400
    - Invalid/malformed data -> 400
    - Special test markers -> various codes
    """
    path = endpoint.get('path', '/')
    headers = headers or {}
    
    # Check Authorization header first
    auth_header = headers.get('authorization', headers.get('Authorization', ''))
    if auth_header:
        # Invalid token patterns
        if auth_header.lower() in ['invalidtoken', 'invalid', 'bad', 'expired']:
            return 401
        # Missing Bearer prefix or malformed
        if auth_header.startswith('InvalidToken') or auth_header == 'Bearer invalid':
            return 401
    
    # No body for POST requests that expect data
    if request_body is None:
        return 400
    
    # Empty body
    if request_body == {} or request_body == []:
        return 400
    
    # Check for explicit invalid markers
    if isinstance(request_body, dict):
        # Empty/invalid blob data
        if 'blob' in path.lower():
            blob_data = request_body.get('blob', '')
            if not blob_data or blob_data == '' or blob_data == 'malformed_blob_data':
                return 400 if blob_data == '' else 500
        
        # Missing required fields for estimatedTotal
        if 'estimatedtotal' in path.lower() or 'estimated' in path.lower():
            # Check for missing required fields
            if 'request_context' in request_body and request_body['request_context'] is None:
                return 400
            if 'products' in request_body:
                products = request_body['products']
                if isinstance(products, list) and products:
                    for p in products:
                        if isinstance(p, dict) and 'type' in p and not p.get('code'):
                            return 400
            # Malformed field triggers 500
            if 'malformed_field' in request_body:
                return 500
        
        # Invalid authorization marker in body
        if request_body.get('_test_auth') == 'invalid':
            return 401
    
    return 200


def generate_mock_response(endpoint: Dict[str, Any], request_body: Any = None, headers: Dict[str, str] = None) -> tuple:
    """
    Generate a mock response for an endpoint.
    
    Returns:
        tuple: (response_body, status_code)
    
    If the endpoint has a saved sample_response, use that.
    Otherwise, generate a reasonable mock based on the endpoint.
    """
    status_code = determine_mock_status_code(endpoint, request_body, headers)
    
    # Handle error responses
    if status_code == 400:
        return {
            "error": "Bad Request",
            "message": "Invalid or missing required fields",
            "status": 400
        }, 400
    
    if status_code == 401:
        return {
            "error": "Unauthorized",
            "message": "Invalid or missing authentication",
            "status": 401
        }, 401
    
    if status_code == 500:
        return {
            "error": "Internal Server Error",
            "message": "An unexpected error occurred",
            "status": 500
        }, 500
    
    # Use saved response if available
    if endpoint.get('sample_response'):
        return endpoint['sample_response'], 200
    
    path = endpoint.get('path', '/')
    name = endpoint.get('name', 'Unknown')
    
    # Generate contextual mock responses based on path/name
    if 'blob' in path.lower() or 'blob' in name.lower():
        return {
            "processed": True,
            "message": "Blob processed successfully",
            "data": {
                "status": "complete",
                "timestamp": "2024-01-15T10:30:00Z"
            }
        }, 200
    
    if 'estimatedtotal' in path.lower() or 'estimated' in name.lower():
        return {
            "total": {
                "currency_code": "USD",
                "gross_total": 725.50,
                "net_total": 650.00,
                "tax_total": 75.50
            },
            "breakdown": {
                "vehicle_charges": 500.50,
                "fees": 100.00,
                "taxes": 75.50,
                "discounts": 0.00
            },
            "products": [
                {
                    "type": "Vehicle",
                    "code": "C",
                    "subtotal": 500.50
                }
            ],
            "status": "calculated"
        }, 200
    
    # Generic success response
    return {
        "success": True,
        "message": f"Mock response for {name}",
        "data": request_body or {},
        "timestamp": "2024-01-15T10:30:00Z"
    }, 200


def create_mock_app(collection_path: str) -> FastAPI:
    """
    Create a FastAPI application that mocks all endpoints from a Postman collection.
    
    Args:
        collection_path: Path to the Postman collection JSON file.
        
    Returns:
        FastAPI application configured with mock endpoints.
    """
    parsed = parse_postman_for_mocking(collection_path)
    
    app = FastAPI(
        title=f"Mock: {parsed['title']}",
        description=f"Mock server auto-generated from Postman collection: {parsed['title']}",
        version="1.0.0"
    )
    
    # Store endpoints for dynamic routing
    endpoint_registry: Dict[str, Dict[str, Dict]] = {}  # {path: {method: endpoint_config}}
    
    for ep in parsed['endpoints']:
        path = ep['path']
        method = ep['method']
        
        if path not in endpoint_registry:
            endpoint_registry[path] = {}
        endpoint_registry[path][method] = ep
        
        logger.info(f"Registered mock endpoint: {method} {path} ({ep['name']})")
    
    @app.get("/")
    async def root():
        """Health check and endpoint listing."""
        return {
            "status": "running",
            "collection": parsed['title'],
            "endpoints": [
                {"method": ep['method'], "path": ep['path'], "name": ep['name']}
                for ep in parsed['endpoints']
            ]
        }
    
    @app.get("/_health")
    async def health():
        """Health check endpoint."""
        return {"status": "healthy"}
    
    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def catch_all(path: str, request: Request):
        """
        Catch-all route that handles all requests and returns mock responses.
        """
        full_path = f"/{path}"
        method = request.method.upper()
        
        # Try to find matching endpoint
        endpoint = None
        
        # Exact match
        if full_path in endpoint_registry:
            if method in endpoint_registry[full_path]:
                endpoint = endpoint_registry[full_path][method]
        
        # Try without trailing slash
        if not endpoint and full_path.endswith('/'):
            path_no_slash = full_path.rstrip('/')
            if path_no_slash in endpoint_registry:
                if method in endpoint_registry[path_no_slash]:
                    endpoint = endpoint_registry[path_no_slash][method]
        
        # Try with trailing slash
        if not endpoint and not full_path.endswith('/'):
            path_with_slash = full_path + '/'
            if path_with_slash in endpoint_registry:
                if method in endpoint_registry[path_with_slash]:
                    endpoint = endpoint_registry[path_with_slash][method]
        
        if not endpoint:
            # Return 404 for unregistered endpoints
            logger.warning(f"No mock found for {method} {full_path}")
            raise HTTPException(
                status_code=404,
                detail=f"Endpoint not found: {method} {full_path}"
            )
        
        # Parse request body
        request_body = None
        try:
            body_bytes = await request.body()
            if body_bytes:
                request_body = json.loads(body_bytes)
        except (json.JSONDecodeError, Exception):
            pass
        
        # Extract headers
        headers = dict(request.headers)
        
        # Generate and return mock response
        response, status_code = generate_mock_response(endpoint, request_body, headers)
        
        logger.info(f"Mock response for {method} {full_path} [status={status_code}]: {json.dumps(response)[:200]}...")
        
        return JSONResponse(content=response, status_code=status_code)
    
    return app


def run_mock_server(collection_path: str, host: str = "0.0.0.0", port: int = 8005):
    """
    Run the mock server.
    
    Args:
        collection_path: Path to Postman collection JSON.
        host: Host to bind to.
        port: Port to run on.
    """
    app = create_mock_app(collection_path)
    logger.info(f"Starting mock server on {host}:{port}")
    logger.info(f"Collection: {collection_path}")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Run mock server from Postman collection")
    parser.add_argument("--collection", "-c", required=True, help="Path to Postman collection JSON")
    parser.add_argument("--host", default="0.0.0.0", help="Host to bind to (default: 0.0.0.0)")
    parser.add_argument("--port", "-p", type=int, default=8005, help="Port to run on (default: 8005)")
    
    args = parser.parse_args()
    
    run_mock_server(args.collection, args.host, args.port)

