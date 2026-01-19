import json
from typing import Dict, List, Any

def parse_postman_collection(file_path: str) -> Dict[str, Any]:
    """
    Parse a Postman collection JSON file into a standard contract format.
    
    Args:
        file_path: Path to the Postman collection JSON file.
        
    Returns:
        Dict containing title, description, and list of endpoints.
    """
    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    
    info = data.get('info', {})
    name = info.get('name', 'Untitled Collection')
    description = info.get('description', '')
    
    items = data.get('item', [])
    endpoints = []
    
    def extract_items(items_list: List[Any]):
        for item in items_list:
            if 'item' in item: # Folder
                extract_items(item['item'])
            elif 'request' in item: # Request
                req = item['request']
                
                # Handle URL
                url_obj = req.get('url', {})
                if isinstance(url_obj, str):
                    url = url_obj
                elif isinstance(url_obj, dict):
                    url = url_obj.get('raw', '')
                else:
                    url = ''
                
                # Handle method
                method = req.get('method', 'GET')
                
                # Handle body
                body_content = ''
                if req.get('body'):
                    mode = req['body'].get('mode')
                    if mode == 'raw':
                        body_content = req['body'].get('raw', '')
                    elif mode == 'formdata':
                        # Simple representation of formdata
                        formdata = req['body'].get('formdata', [])
                        body_content = json.dumps({field.get('key'): field.get('value') for field in formdata})
                    elif mode == 'urlencoded':
                        urlencoded = req['body'].get('urlencoded', [])
                        body_content = json.dumps({field.get('key'): field.get('value') for field in urlencoded})
                
                # Handle headers
                headers = {}
                for header in req.get('header', []):
                    if header.get('key'):
                        headers[header['key']] = header.get('value', '')

                endpoints.append({
                    'name': item.get('name', 'Untitled Request'),
                    'method': method,
                    'path': url, # storing full URL as path for now, or we could parse it
                    'headers': headers,
                    'body': body_content,
                    'description': req.get('description', '')
                })

    extract_items(items)
    
    return {
        'title': name,
        'description': description,
        'endpoints': endpoints,
        'source_type': 'postman_collection'
    }

