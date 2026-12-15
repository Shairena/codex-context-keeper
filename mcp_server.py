"""Local stdio protocol for Keeper management."""
import json
import sys
from version import VERSION


def serve_stdio(tools, instructions, call, *, name='codex-context-keeper'):
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        for line in sys.stdin.buffer:
            rid = None
            try:
                request = json.loads(line)
                rid = request.get('id')
                method = request.get('method')
                if rid is None:
                    continue
                if method == 'initialize':
                    result = {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}},
                        'serverInfo': {'name': name, 'version': VERSION},
                        'instructions': instructions}
                elif method == 'ping':
                    result = {}
                elif method == 'tools/list':
                    result = {'tools': tools}
                elif method == 'tools/call':
                    params = request.get('params', {})
                    args = params.get('arguments', {})
                    try:
                        value = call(params['name'], args)
                        result = {'content': [{'type': 'text', 'text': json.dumps(value, ensure_ascii=False)}], 'isError': False}
                    except Exception as exc:
                        result = {'content': [{'type': 'text', 'text': str(exc)}], 'isError': True}
                else:
                    print(json.dumps({'jsonrpc': '2.0', 'id': rid, 'error': {'code': -32601, 'message': 'Method not found'}}), flush=True)
                    continue
                print(json.dumps({'jsonrpc': '2.0', 'id': rid, 'result': result}, ensure_ascii=False), flush=True)
            except Exception:
                print(json.dumps({'jsonrpc': '2.0', 'id': rid, 'error': {'code': -32600, 'message': 'Invalid request'}}), flush=True)
    finally:
        sys.stdout.flush()
