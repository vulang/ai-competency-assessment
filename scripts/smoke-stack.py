#!/usr/bin/env python3
"""Exercise the local compose stack with synthetic accounts, real CTT inference and CV intake."""
import argparse
import io
import json
import time
import urllib.error
import urllib.request
import urllib.parse
import uuid
import zipfile

# Synthetic identifying values placed in the smoke CVs; verify-stack.sh checks where they end up.
CV_PII = ['Phạm Thị Ngọc Diệp', 'ngocdiep.pham96@gmail.com', '0938 271 645', '079196012345',
          'Tran Minh Khoa', 'khoa.tran.smoke@outlook.com', 'CV_PhamThiNgocDiep.docx']


def request(base, path, data=None, token=None, form=False, method=None):
    headers = {}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    body = None
    if data is not None:
        headers['Content-Type'] = 'application/x-www-form-urlencoded' if form else 'application/json'
        body = urllib.parse.urlencode(data).encode() if form else json.dumps(data).encode()
    req = urllib.request.Request(base + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            content = response.read().decode()
            try:
                value = json.loads(content) if content else None
            except json.JSONDecodeError:
                value = content
            return response.status, value
    except urllib.error.HTTPError as error:
        return error.code, None


def upload(base, path, file_name, data, token):
    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{file_name}"\r\n'
            'Content-Type: application/octet-stream\r\n\r\n').encode() + data + f'\r\n--{boundary}--\r\n'.encode()
    req = urllib.request.Request(base + path, data=body, method='POST', headers={
        'Authorization': f'Bearer {token}', 'Content-Type': f'multipart/form-data; boundary={boundary}'})
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as error:
        return error.code, None


def cv_docx():
    paragraphs = ['PHẠM THỊ NGỌC DIỆP', 'Data Analyst', 'Điện thoại: 0938 271 645 | Email: ngocdiep.pham96@gmail.com',
                  'Địa chỉ: 25 Nguyễn Văn Cừ, Phường 4, Quận 5, TP.HCM', 'CCCD: 079196012345', '',
                  'KINH NGHIỆM LÀM VIỆC', 'Data Analyst – Công ty Cổ phần MoMo (2022 – 2024)',
                  '• Xây dựng dashboard Power BI theo dõi chất lượng dữ liệu giao dịch hằng ngày.',
                  '• Huấn luyện mô hình XGBoost dự báo rời bỏ, so sánh với baseline hồi quy logistic.',
                  '• Viết prompt và quy trình kiểm tra đầu ra của ChatGPT cho nhóm chăm sóc khách hàng.',
                  'HỌC VẤN', 'Trường Đại học Kinh tế TP.HCM, 2018 – 2022', 'KỸ NĂNG', 'Python, SQL, Power BI, XGBoost, ChatGPT']
    xml = ''.join(f'<w:p><w:r><w:t xml:space="preserve">{p}</w:t></w:r></w:p>' for p in paragraphs)
    files = {
        '[Content_Types].xml': '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
        'package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
        'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/'
        'document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>',
        '_rels/.rels': '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/'
        'package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
        '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        'word/document.xml': '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.'
        f'org/wordprocessingml/2006/main"><w:body>{xml}</w:body></w:document>',
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def cv_pdf():
    """A one-page text PDF with the standard Helvetica font (ASCII only)."""
    lines = ['Tran Minh Khoa', 'Machine Learning Intern', 'Phone: +84 912 334 556 | Email: khoa.tran.smoke@outlook.com',
             'github.com/khoatran-smoke', '', 'WORK EXPERIENCE', 'AI Intern - KMS Technology (06/2023 - 12/2023)',
             '- Fine-tuned a PhoBERT classifier and compared it against a TF-IDF baseline.',
             '- Built a data validation pipeline with Pandas and checked for label leakage.',
             '- Documented model limitations and bias checks for the product team.', '',
             'EDUCATION', 'University of Science, VNU-HCM, 2020 - 2024', '', 'SKILLS',
             'Python, PyTorch, scikit-learn, SQL, Docker, LangChain']
    escaped = [line.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)') for line in lines]
    stream = 'BT /F1 11 Tf 50 790 Td 16 TL ' + ' '.join(f"({line}) '" for line in escaped) + ' ET'
    objects = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> '
               '/Contents 5 0 R >>', '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               f'<< /Length {len(stream)} >>\nstream\n{stream}\nendstream']
    out, offsets = b'%PDF-1.4\n', []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f'{number} 0 obj\n{body}\nendobj\n'.encode('latin-1')
    xref = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    out += ''.join(f'{offset:010d} 00000 n \n' for offset in offsets).encode()
    out += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    return out


def check_cv_intake(api, admin):
    """Phase 3: consent-gated upload, real preprocessing by cv-analyzer, de-identified result."""
    status, _ = request(api, '/api/admin/cv/consent-forms', {
        'version': 'consent-smoke', 'title': 'Smoke consent', 'retentionMonths': 24,
        'bodyVi': 'Mục đích nghiên cứu; tệp gốc bị xóa sau {retention_months} tháng.',
        'bodyEn': 'Research purpose; originals are deleted after {retention_months} months.'}, admin)
    assert status == 201
    assert request(api, '/api/admin/cv/consent-forms/consent-smoke/publish', {'approvedBy': 'Smoke test'}, admin)[0] == 200
    email = 'cv-phase3@example.com'
    assert request(api, '/api/account/register', {'email': email, 'password': 'Password123!'})[0] == 201
    token = login(api, email)
    assert upload(api, '/api/cv', 'cv.docx', cv_docx(), token)[0] == 409  # consent first
    assert request(api, '/api/cv/consent', {
        'version': 'consent-smoke', 'confirmations': ['read', 'adult', 'processing', 'withdrawal']}, token)[0] == 201
    ids = []
    for name, data in [('CV_PhamThiNgocDiep.docx', cv_docx()), ('cv-tran.pdf', cv_pdf())]:
        status, accepted = upload(api, '/api/cv', name, data, token)
        assert status == 202, status
        ids.append(accepted['id'])
    for document_id in ids:
        for _ in range(120):
            status, state = request(api, f'/api/cv/{document_id}/status', token=token)
            if state['status'] not in ('Pending', 'Processing'):
                break
            time.sleep(1)
        assert state['status'] == 'Ready', state
        status, detail = request(api, f'/api/cv/{document_id}', token=token)
        assert status == 200 and detail['preprocessingVersion'] == 'pp-v1'
        text = detail['text']
        assert text.startswith('[NAME]') and '[EMAIL]' in text and '[PHONE]' in text, text[:200]
        assert all(value.lower() not in text.lower() for value in CV_PII), text
        assert 'EXPERIENCE' in [s['label'] for s in detail['sections']]
        assert 'Power BI' in text or 'PyTorch' in text
    status, documents = request(api, '/api/admin/cv/documents?purpose=quality_review', token=admin)
    assert status == 200 and len(documents) == 2 and all('fileName' not in d for d in documents)
    return ids


def check_cv_annotation(api, admin, ids):
    """Phase 4: the PII-verification gate, annotation runs through cv-analyzer, and the dataset export."""
    status, run = request(api, '/api/admin/annotation/runs', {'sources': ['A']}, admin)
    assert status == 202 and run['queued'] == 0 and run['awaitingPiiVerification'] == 2, run
    results = {t: {'total': 30, 'removed': 30, 'recall': 1.0} for t in ('EMAIL', 'PHONE', 'NAME')}
    status, verified = request(api, '/api/admin/annotation/pii-verifications', {
        'preprocessingVersion': 'pp-v1', 'documents': 30, 'byType': results, 'notes': 'smoke'}, admin)
    assert status == 200 and verified['passed'], verified
    status, run = request(api, '/api/admin/annotation/runs', {'sources': ['A']}, admin)
    assert status == 202 and run['queued'] == 2, run
    for _ in range(120):
        status, rows = request(api, '/api/admin/annotation/documents?purpose=annotation&source=A', token=admin)
        tasks = [t for r in rows for t in r['tasks']]
        if len(tasks) == 4 and all(t['status'] in ('Done', 'Failed') for t in tasks):
            break
        time.sleep(1)
    # Compose acceptance runs without an LLM endpoint: the analyzer must answer, and refuse cleanly.
    assert len(tasks) == 4 and all(t['status'] == 'Done' or t['errorCode'] == 'annotator_not_configured' for t in tasks), tasks
    status, exported = request(api, '/api/admin/annotation/export?purpose=research_analysis&sources=A', token=admin)
    lines = [json.loads(line) for line in exported.splitlines() if line.strip()]
    assert status == 200 and sorted(r['id'] for r in lines) == sorted(ids)
    assert all(value.lower() not in exported.lower() for value in CV_PII)


def check_cv_analysis(api, admin, ids):
    """Phase 8: bundle registration and activation, then queued analysis answered by the Tier 1 fallback."""
    status, synced = request(api, '/api/admin/cv/models/sync', {}, admin)
    assert status == 200 and synced['registered'] == ['cv-bundle-smoke'], synced
    assert request(api, '/api/admin/cv/models/cv-bundle-smoke/activate', {}, admin)[0] == 200
    token = login(api, 'cv-phase3@example.com')
    for document_id in ids:
        assert request(api, f'/api/cv/{document_id}/analyze', {}, token)[0] == 202
    for document_id in ids:
        for _ in range(120):
            status, profile = request(api, f'/api/cv/{document_id}/profile', token=token)
            if profile['status'] in ('Done', 'Failed'):
                break
            time.sleep(1)
        assert profile['status'] == 'Done' and profile['tierUsed'] == 'tier1' and profile['fallback'], profile
        assert len(profile['groups']) == 7
        assert all((g['level'] is None) == (g['status'] == 'NEEDS_REVIEW') for g in profile['groups'])
        text = request(api, f'/api/cv/{document_id}', token=token)[1]['text']
        spans = [text[e['start']:e['end']] for g in profile['groups'] for e in g['evidence']]
        assert spans and all(s.strip() for s in spans), profile
    status, summary = request(api, '/api/admin/cv/predictions/summary', token=admin)
    assert status == 200 and summary['byStatus'] == {'Done': 2}, summary
    assert summary['preprocessing']['processed'] >= 2 and summary['preprocessing']['failed'] == 0, summary
    print('CV analysis latency (ms):', json.dumps({k: summary[k] for k in ('analysisMs', 'requestToResultMs')}))


def check_integration(api, admin):
    """Phase 9: the participant with analysed CVs takes the standard test and gets both profiles side by side."""
    token = login(api, 'cv-phase3@example.com')
    status, body = request(api, '/api/integration/report', token=token)
    assert status == 200 and body == {'hasCvProfile': True, 'hasTestProfile': False, 'report': None}, body
    status, started = request(api, '/api/candidate/tests/start-standard', {}, token)
    assert status == 200
    path = f"/api/candidate/tests/sessions/{started['sessionId']}"
    questions = request(api, path, token=token)[1]['questions']
    answers = [{'questionId': q['id'], 'answer': 'A. Correct'} for q in questions]
    assert request(api, f'{path}/submit', {'responses': answers}, token)[0] == 200
    report = request(api, '/api/integration/report', token=token)[1]['report']
    assert report['rulesVersion'] == 'int-v1' and len(report['groups']) == 7, report
    for group in report['groups']:
        cv = group['cvLevel']
        expected = None if cv is None else 'CV_NO_EVIDENCE' if cv == 0 else 'TEST_HIGHER' if cv == 1 else 'CONSISTENT'
        assert group['testLevel'] == 3 and group['state'] == expected, group
    status, summary = request(api, '/api/admin/integration/summary', token=admin)
    assert status == 200 and summary['participants'] == 1, summary
    assert summary['total']['compared'] + summary['total']['notCompared'] == 7, summary
    status, table = request(api, '/api/admin/integration/export', token=admin)
    assert status == 200 and len(table.strip().splitlines()) == 9, table
    assert request(api, '/api/admin/integration/cases', token=admin)[0] == 400  # a purpose is required
    status, cases = request(api, '/api/admin/integration/cases?purpose=research_analysis', token=admin)
    assert status == 200 and len(cases) == 1 and started['sessionId'] not in json.dumps(cases), cases


def check_usability(api, admin):
    """Phase 10: a participant who used the system answers the SUS survey, and staff get the scores without accounts."""
    token = login(api, 'cv-phase3@example.com')
    status, body = request(api, '/api/usability', token=token)
    assert status == 200 and body == {'eligible': True, 'response': None}, body
    answers = {'answers': [5, 1] * 5, 'comment': 'Synthetic comment', 'language': 'en'}
    assert request(api, '/api/usability', {**answers, 'answers': [6] * 10}, token, method='PUT')[0] == 400
    assert request(api, '/api/usability', answers, token, method='PUT')[0] == 204
    assert request(api, '/api/admin/usability/summary', token=token)[0] == 403
    status, summary = request(api, '/api/admin/usability/summary', token=admin)
    assert status == 200 and summary['scores']['mean'] == 100 and summary['comments'] == ['Synthetic comment'], summary
    status, table = request(api, '/api/admin/usability/export', token=admin)
    assert status == 200 and len(table.strip().splitlines()) == 2 and 'Synthetic' not in table, table


def login(base, email):
    status, body = request(base, '/connect/token', {
        'grant_type': 'password', 'client_id': 'ai-competency-ui', 'username': email,
        'password': 'Password123!', 'scope': 'openid profile email roles'
    }, form=True)
    assert status == 200, f'Login returned {status}'
    return body['access_token']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--api', required=True)
    parser.add_argument('--ui', required=True)
    parser.add_argument('--ml', required=True)
    parser.add_argument('--generator', required=True)
    parser.add_argument('--cv', required=True)
    parser.add_argument('--pii-out', help='write the synthetic CV identifiers here for storage checks')
    args = parser.parse_args()
    for base in [args.api, args.ml, args.generator, args.cv]:
        assert request(base, '/health')[0] == 200
    with urllib.request.urlopen(args.ui + '/candidate/register') as page:
        assert 'app-root' in page.read().decode()
    admin = login(args.api, 'admin@example.com')
    status, framework = request(args.api, '/api/framework/active', token=admin)
    assert status == 200 and len(framework['domains']) == 7
    status, features = request(args.api, '/api/features')
    assert status == 200 and features['adaptiveTesting'] is False
    # Phase 2: questions are reviewed before publication; a standard form takes 5 per group.
    for group in framework['domains']:
        for level in ['Basic', 'Basic', 'Intermediate', 'Intermediate', 'Advanced']:
            status, question = request(args.api, '/api/questions', {
                'title': f"Smoke {group['code']} {level}", 'prompt': 'Choose A', 'type': 'mcq_single',
                'competencyGroupId': group['name'], 'competencyLevelId': level, 'difficulty': 2,
                'options': ['A. Correct', 'B. Incorrect'], 'answer': 'A', 'status': 'draft'
            }, admin)
            assert status == 201
            assert request(args.api, f"/api/questions/{question['id']}/review", {'note': 'Smoke review'}, admin)[0] == 200
            assert request(args.api, f"/api/questions/{question['id']}", {**question, 'status': 'published'}, admin, method='PUT')[0] == 200
    status, form = request(args.api, '/api/tests', {
        'name': 'Smoke standard form', 'isStandard': True, 'seed': 7, 'passPercent': 70,
        'groupQuotas': {group['code']: 5 for group in framework['domains']}
    }, admin)
    assert status == 201 and len(form['questions']) == 35 and form['standardIssues'] == []
    status, published = request(args.api, f"/api/tests/{form['id']}/publish", {}, admin)
    assert status == 200 and published['status'] == 'active' and published['passingScore'] == 25
    accounts = []
    for name in ['alice', 'bob']:
        email = f'{name}-phase2@example.com'
        assert request(args.api, '/api/account/register', {'email': email, 'password': 'Password123!'})[0] == 201
        token = login(args.api, email)
        assert request(args.api, '/api/questions', token=token)[0] == 403
        assert request(args.ui, '/api/framework/active', token=token)[0] == 200
        assert request(args.api, '/api/adaptivetests/start', {}, token)[0] == 404
        status, started = request(args.api, '/api/candidate/tests/start-standard', {}, token)
        assert status == 200
        accounts.append((token, started['sessionId']))
    alice, bob = accounts
    assert alice[1] != bob[1]
    assert request(args.api, f'/api/candidate/tests/sessions/{alice[1]}', token=bob[0])[0] == 404
    for index, (token, session_id) in enumerate(accounts):
        status, session = request(args.api, f'/api/candidate/tests/sessions/{session_id}', token=token)
        assert status == 200 and len(session['questions']) == 35
        assert all('answer' not in q['metadata'] for q in session['questions'])
        answers = [{'questionId': q['id'], 'answer': 'A. Correct' if index == 0 else 'B. Incorrect'} for q in session['questions']]
        assert request(args.api, f'/api/candidate/tests/sessions/{session_id}/submit', {'responses': answers}, token)[0] == 200
        status, result = request(args.api, f'/api/candidate/tests/sessions/{session_id}/result', token=token)
        assert status == 200 and result['totalScore'] == (35 if index == 0 else 0)
        assert result['passScore'] == 25 and result['passed'] == (index == 0)
        assert [g['percent'] for g in result['groupScores']] == [100 if index == 0 else 0] * 7
        status, history = request(args.api, '/api/candidate/tests/history', token=token)
        assert status == 200 and len(history) == 1 and history[0]['sessionId'] == session_id
    # Levels come from the approved tl-v1 rule, which the migrations make active.
    for index, (token, session_id) in enumerate(accounts):
        status, profile = request(args.api, '/api/competency/test-profile', token=token)
        assert status == 200 and profile['sessionId'] == session_id
        assert {g['levelCode'] for g in profile['groups']} == {'ADVANCED' if index == 0 else 'BASIC'}
        assert {g['levelMappingVersion'] for g in profile['groups']} == {'tl-v1'}
    # Real CTT inference through the API and ML service.
    status, analysis = request(args.api, f"/api/tests/{form['id']}/item-analysis", token=admin)
    assert status == 200 and analysis['analysis']['nRespondents'] == 2 and analysis['analysis']['nItems'] == 35
    assert analysis['analysis']['reliability']['alpha'] is not None
    status, summary = request(args.api, f"/api/reports/summary?examId={form['id']}", token=admin)
    assert status == 200 and summary['attempts'] == 2 and summary['passRate'] == 50
    ids = check_cv_intake(args.api, admin)
    check_cv_annotation(args.api, admin, ids)
    check_cv_analysis(args.api, admin, ids)
    check_integration(args.api, admin)
    check_usability(args.api, admin)
    if args.pii_out:
        with open(args.pii_out, 'w', encoding='utf-8') as handle:
            handle.write('\n'.join(CV_PII) + '\n')
    print('Compose acceptance passed: service health, UI/proxy, real token authorization, reviewed questions, '
          'standard form publication, two isolated candidates, seven-group scores and levels, CTT via the ML service, '
          'reports, consent-gated CV upload de-identified by cv-analyzer, PII-gated annotation runs, dataset export, '
          'queued competency profiles from a registered model bundle, and the comparison of CV and test profiles.')


if __name__ == '__main__':
    main()
