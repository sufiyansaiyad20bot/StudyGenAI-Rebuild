import urllib.request, json, urllib.error, time

BASE = 'http://127.0.0.1:8000/api'
RUN_ID = str(int(time.time() * 1000))[-8:]
EMAIL = f'e2e_{RUN_ID}@test.com'
EMAIL2 = f'user2_{RUN_ID}@test.com'
token = None
errors = []

def check(condition, msg):
    if not condition:
        errors.append(msg)
        print(f"  FAIL: {msg}")
    else:
        print(f"  OK: {msg}")

# 1. Health
try:
    r = urllib.request.urlopen(BASE + '/health')
    h = json.loads(r.read().decode())
    check(h['status'] == 'ok', f"health status ok: {h['status']}")
    check(h['llm_configured'] == True, "LLM configured")
    check(h['vector_backend'] in ('faiss', 'numpy-fallback'), f"vector backend: {h['vector_backend']}")
except Exception as e:
    check(False, f"health: {e}")

# 2. Register
try:
    data = json.dumps({'name':'Test User','email':EMAIL,'password':'password123','level':'beginner'}).encode()
    req = urllib.request.Request(BASE+'/auth/register', data=data, headers={'Content-Type':'application/json'})
    r = urllib.request.urlopen(req)
    resp = json.loads(r.read().decode())
    check(resp.get('token'), "register returns token")
    check(resp.get('user',{}).get('name') == 'Test User', "register returns user")
except Exception as e:
    check(False, f"register: {e}")

# 3. Login
try:
    data = json.dumps({'email':EMAIL,'password':'password123'}).encode()
    req = urllib.request.Request(BASE+'/auth/login', data=data, headers={'Content-Type':'application/json'})
    r = urllib.request.urlopen(req)
    resp = json.loads(r.read().decode())
    token = resp.get('token')
    check(token, "login returns token")
except Exception as e:
    check(False, f"login: {e}")

# 4. Create notebook
try:
    data = json.dumps({'title':'Cloud Computing','color':0}).encode()
    req = urllib.request.Request(BASE+'/notebooks', data=data, headers={'Content-Type':'application/json','Authorization':'Bearer '+token})
    r = urllib.request.urlopen(req)
    nb = json.loads(r.read().decode())
    nbid = nb['notebook']['id']
    check(nb['notebook']['title'] == 'Cloud Computing', f"notebook created: {nb['notebook']['title']}")
except Exception as e:
    check(False, f"create notebook: {e}")

# 5. Upload document
try:
    boundary = '----E2EBoundary'
    body = (
        '--' + boundary + '\r\n'
        'Content-Disposition: form-data; name="files"; filename="cloud.txt"\r\n'
        'Content-Type: text/plain\r\n\r\n'
        'Cloud computing is the on-demand availability of computing resources such as storage and processing power, without direct active management by the user. Virtualization allows multiple virtual machines to run on a single physical host. The main types are IaaS, PaaS, and SaaS.\r\n'
        '--' + boundary + '--\r\n'
    ).encode()
    req = urllib.request.Request(BASE+f'/notebooks/{nbid}/sources', data=body, headers={
        'Content-Type': f'multipart/form-data; boundary={boundary}',
        'Authorization': 'Bearer '+token
    })
    r = urllib.request.urlopen(req)
    upload_resp = json.loads(r.read().decode())
    check(len(upload_resp['results']) == 1 and upload_resp['results'][0]['ok'], "document uploaded")
    sid = upload_resp['results'][0]['source']['id']
except Exception as e:
    check(False, f"upload: {e}")
    sid = None

# Wait for processing (keyword-only, should be fast)
import time
if sid:
    for _ in range(10):
        try:
            req = urllib.request.Request(BASE+f'/notebooks/{nbid}/sources', headers={'Authorization':'Bearer '+token})
            r = urllib.request.urlopen(req)
            srcs = json.loads(r.read().decode())['sources']
            s = [x for x in srcs if x['id'] == sid][0]
            if s['status'] != 'processing':
                break
        except: pass
        time.sleep(1)
    check(s['status'] == 'ready', f"document status: {s['status']}")
    check(s['chunk_count'] > 0, f"chunks: {s['chunk_count']}")

# 6. Ask AI (RAG chat)
if sid:
    try:
        chat_data = json.dumps({'message':'What is cloud computing?','source_ids':[sid]}).encode()
        req = urllib.request.Request(BASE+f'/notebooks/{nbid}/chat', data=chat_data, headers={
            'Content-Type':'application/json','Authorization':'Bearer '+token
        })
        r = urllib.request.urlopen(req)
        body_text = r.read().decode()
        check('data:' in body_text, "SSE stream received")
        # Parse the final "done" event and verify the assistant answer is real content
        assistant_content = ''
        for line in body_text.splitlines():
            line = line.strip()
            if not line.startswith('data:'):
                continue
            try:
                ev = json.loads(line[5:].strip())
            except Exception:
                continue
            if ev.get('type') == 'done':
                am = ev.get('assistant_message') or {}
                assistant_content = am.get('content') or ''
        has_answer = len(assistant_content.strip()) > 40 and not assistant_content.lower().startswith(('sorry', "i couldn't", "i can't", 'could not'))
        check(has_answer, f"chat has content (answer length {len(assistant_content)})")
        # Check for final event
        check('"type":"done"' in body_text or '"type": "done"' in body_text, "chat completed")
    except Exception as e:
        check(False, f"chat: {e}")

# 7. Quiz generation
if sid:
    try:
        data = json.dumps({'source_ids':[sid]}).encode()
        req = urllib.request.Request(BASE+f'/notebooks/{nbid}/quiz', data=data, headers={
            'Content-Type':'application/json','Authorization':'Bearer '+token
        }, method='POST')
        r = urllib.request.urlopen(req, timeout=120)
        quiz = json.loads(r.read().decode())
        qs = quiz.get('quiz',{}).get('questions',[])
        check(len(qs) == 15, f"quiz has 15 questions: {len(qs)}")
    except Exception as e:
        check(False, f"quiz: {e}")

# 8. Revision notes
if sid:
    try:
        data = json.dumps({}).encode()
        req = urllib.request.Request(BASE+f'/sources/{sid}/note', data=data, headers={
            'Content-Type':'application/json','Authorization':'Bearer '+token
        }, method='POST')
        r = urllib.request.urlopen(req, timeout=120)
        check(r.status == 200, "revision note generation started")
    except Exception as e:
        check(False, f"revision: {e}")

# 9. Cross-user isolation (register second user, try to access first user's notebook)
try:
    data = json.dumps({'name':'User2','email':EMAIL2,'password':'password123','level':'beginner'}).encode()
    req = urllib.request.Request(BASE+'/auth/register', data=data, headers={'Content-Type':'application/json'})
    r = urllib.request.urlopen(req)
    resp2 = json.loads(r.read().decode())
    token2 = resp2.get('token')
    req = urllib.request.Request(BASE+f'/notebooks/{nbid}', headers={'Authorization':'Bearer '+token2})
    try:
        urllib.request.urlopen(req)
        check(False, "cross-user access should be blocked")
    except urllib.error.HTTPError as e:
        check(e.code == 404, f"cross-user notebook returns 404: {e.code}")
except Exception as e:
    check(False, f"isolation: {e}")

# Summary
print()
if errors:
    print(f"FAILED: {len(errors)} check(s) failed")
else:
    print("ALL CHECKS PASSED")
