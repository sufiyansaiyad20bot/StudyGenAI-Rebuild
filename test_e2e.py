import urllib.request, json, urllib.error

BASE = 'http://127.0.0.1:8000/api'
token = None

# Login
data = json.dumps({'email': 'test@example.com', 'password': 'password123'}).encode()
req = urllib.request.Request(BASE + '/auth/login', data=data, headers={'Content-Type': 'application/json'})
r = urllib.request.urlopen(req)
token = json.loads(r.read().decode())['token']
print('LOGIN OK')

# Upload a TXT document
boundary = '----WebKitFormBoundary7MA4YWxkTrZZ0gW'
body = (
    '--' + boundary + '\r\n'
    'Content-Disposition: form-data; name="files"; filename="test.txt"\r\n'
    'Content-Type: text/plain\r\n\r\n'
    'Cloud computing is the on-demand availability of computing resources such as storage and processing power, without direct active management by the user. Virtualization allows multiple virtual machines to run on a single physical host.\r\n'
    '--' + boundary + '--\r\n'
).encode()
req = urllib.request.Request(BASE + '/notebooks/1/sources', data=body, headers={
    'Content-Type': 'multipart/form-data; boundary=' + boundary,
    'Authorization': 'Bearer ' + token
})
try:
    r = urllib.request.urlopen(req)
    print('UPLOAD:', r.read().decode())
except urllib.error.HTTPError as e:
    print('UPLOAD ERROR:', e.code, e.read().decode())

# List sources
req = urllib.request.Request(BASE + '/notebooks/1/sources', headers={'Authorization': 'Bearer ' + token})
r = urllib.request.urlopen(req)
sources = json.loads(r.read().decode())['sources']
print('SOURCES:', len(sources), 'documents')
for s in sources:
    print('  -', s['filename'], s['status'])

# Ask AI (RAG chat)
chat_data = json.dumps({'message': 'What is cloud computing?', 'source_ids': [s['id'] for s in sources]}).encode()
req = urllib.request.Request(BASE + '/notebooks/1/chat', data=chat_data, headers={
    'Content-Type': 'application/json',
    'Authorization': 'Bearer ' + token
})
try:
    r = urllib.request.urlopen(req)
    print('CHAT (SSE):', r.read().decode()[:500])
except urllib.error.HTTPError as e:
    print('CHAT ERROR:', e.code, e.read().decode())

print('FULL E2E TEST COMPLETE')
