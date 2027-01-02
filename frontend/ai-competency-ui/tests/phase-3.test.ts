import '@angular/compiler';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createEnvironmentInjector, runInInjectionContext, Injector, inject } from '@angular/core';
import { FormBuilder } from '@angular/forms';
import { HttpBackend, HttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Subject, of } from 'rxjs';
import { CvService } from '../src/app/core/cv/cv.service';
import { PredictionService } from '../src/app/core/cv/prediction.service';
import { cvError, sectionBlocks, tokenSegments, uploadProblem } from '../src/app/core/cv/cv-display';
import { CandidateCvComponent } from '../src/app/features/candidate/cv/candidate-cv.component';
import { CvAdminComponent } from '../src/app/features/admin/cv/cv-admin.component';
import { CvConsentForm, CvConsentState, CvSummary } from '../src/app/models/cv.model';
import { environment } from '../src/environments/environment';

const form: CvConsentForm = {
  version: 'consent-v1', status: 'Published', isActive: true, title: 'Consent', bodyVi: 'Giữ 24 tháng', bodyEn: 'Kept 24 months',
  retentionMonths: 24, approvedBy: 'Supervisor', approvalNotes: null, publishedAt: '2026-11-05',
  confirmations: [{ code: 'read', textVi: 'Đã đọc', textEn: 'Read' }, { code: 'processing', textVi: 'Đồng ý', textEn: 'Agree' }]
};

function document(id: string, status: CvSummary['status']): CvSummary {
  return { id, status, fileName: `${id}.pdf`, format: 'pdf', qualityFlags: [], autoInferenceAllowed: status === 'Ready',
    preprocessingVersion: null, errorCode: null, processedAt: null, createdAt: '2026-11-05', purgeAfter: null, originalDeleted: false,
    analysisStatus: null };
}

test('display helpers highlight tokens, split sections and explain errors', () => {
  assert.deepEqual(tokenSegments('Hi [NAME], mail [EMAIL].'), [
    { text: 'Hi ', token: false }, { text: '[NAME]', token: true }, { text: ', mail ', token: false },
    { text: '[EMAIL]', token: true }, { text: '.', token: false }]);
  const text = '[NAME]\nKINH NGHIỆM\nData Scientist';
  assert.deepEqual(sectionBlocks(text, [
    { label: 'HEADER', heading: '', start: 0, body_start: 0, end: 7, language: 'und' },
    { label: 'EXPERIENCE', heading: 'KINH NGHIỆM', start: 7, body_start: 19, end: text.length, language: 'en' }
  ]).map(b => [b.label, b.body]), [['HEADER', '[NAME]'], ['EXPERIENCE', 'Data Scientist']]);
  // The analyzer counts an emoji as one character, JavaScript as two.
  assert.deepEqual(sectionBlocks('📧 [EMAIL]\nSKILLS\nSQL', [
    { label: 'HEADER', heading: '', start: 0, body_start: 0, end: 9, language: 'und' },
    { label: 'SKILLS', heading: 'SKILLS', start: 10, body_start: 17, end: 20, language: 'en' }
  ]).map(b => b.body), ['📧 [EMAIL]', 'SQL']);
  assert.match(uploadProblem(new File(['x'], 'cv.doc'), 100)!, /PDF and DOCX/);
  assert.match(uploadProblem(new File(['x'.repeat(200)], 'cv.pdf'), 100)!, /upload limit/);
  assert.equal(uploadProblem(new File(['x'], 'CV.DOCX'), 100), null);
  assert.match(cvError({ error: { error: 'consent_required' }, status: 409 }, 'x'), /consent/);
  assert.equal(cvError({ error: null, status: 500 }, 'Fallback'), 'Fallback');
});

test('CV service sends consent, uploads and staff reads to the CV API', () => {
  const injector = createEnvironmentInjector([
    provideHttpClientTesting(), { provide: HttpClient, useFactory: () => new HttpClient(inject(HttpBackend)) }, CvService
  ], Injector.NULL as any);
  const service = injector.get(CvService);
  const http = injector.get(HttpTestingController);
  try {
    service.giveConsent('consent-v1', ['read']).subscribe();
    const consent = http.expectOne(`${environment.apiUrl}/api/cv/consent`);
    assert.equal(consent.request.method, 'POST');
    assert.deepEqual(consent.request.body, { version: 'consent-v1', confirmations: ['read'] });
    consent.flush({});
    service.upload(new File(['%PDF'], 'cv.pdf')).subscribe();
    const upload = http.expectOne(`${environment.apiUrl}/api/cv`);
    assert.ok(upload.request.body instanceof FormData);
    assert.equal((upload.request.body as FormData).get('file') instanceof File, true);
    upload.flush({ id: '1', status: 'Pending' });
    service.documents('quality_review', 'Ready').subscribe();
    const list = http.expectOne(r => r.url === `${environment.apiUrl}/api/admin/cv/documents`);
    assert.equal(list.request.params.get('purpose'), 'quality_review');
    assert.equal(list.request.params.get('status'), 'Ready');
    list.flush([]);
    service.document('7', 'annotation').subscribe();
    http.expectOne(r => r.url === `${environment.apiUrl}/api/admin/cv/documents/7` && r.params.get('purpose') === 'annotation').flush({});
    service.publishConsentForm('consent-v2', 'Ethics board', 'Ref 12').subscribe();
    const publish = http.expectOne(`${environment.apiUrl}/api/admin/cv/consent-forms/consent-v2/publish`);
    assert.deepEqual(publish.request.body, { approvedBy: 'Ethics board', approvalNotes: 'Ref 12' });
    publish.flush(form);
    service.withdraw().subscribe();
    assert.equal(http.expectOne(`${environment.apiUrl}/api/cv/consent/withdraw`).request.method, 'POST');
    http.verify();
  } finally { injector.destroy(); }
});

test('candidate page asks for every confirmation, then uploads, polls and withdraws', () => {
  let state: CvConsentState = { form, consent: null, consentCurrent: false, maxUploadBytes: 1000 };
  let documents: CvSummary[] = [];
  const analysis = ['Queued', 'Done'];
  const calls: unknown[][] = [];
  const injector = createEnvironmentInjector([{ provide: CvService, useValue: {
    consent: () => of(state),
    list: () => of(documents),
    giveConsent: (...args: unknown[]) => {
      calls.push(['consent', ...args]);
      state = { ...state, consent: { formVersion: 'consent-v1', acceptedAt: '' }, consentCurrent: true };
      documents = [document('a', 'Processing')];
      return of({});
    },
    upload: (file: File) => { calls.push(['upload', file.name]); return of({ id: 'b', status: 'Pending' }); },
    status: (id: string) => of({ ...document(id, 'Ready'), qualityFlags: ['ocr_used'], analysisStatus: analysis.shift() }),
    withdraw: () => { calls.push(['withdraw']); state = { ...state, consent: null, consentCurrent: false }; return of({ deletedDocuments: 1 }); }
  } }, { provide: PredictionService, useValue: {} }], Injector.NULL as any);
  try {
    const component = runInInjectionContext(injector, () => new CandidateCvComponent());
    assert.equal(component.canUpload(), false);
    component.toggle('read', true);
    component.accept();
    assert.equal(calls.length, 0);
    component.toggle('processing', true);
    assert.equal(component.allConfirmed(), true);
    component.accept();
    assert.deepEqual(calls[0], ['consent', 'consent-v1', ['read', 'processing']]);
    assert.equal(component.canUpload(), true);
    assert.equal(component.documents()[0].status, 'Processing');
    component.refreshPending();
    assert.equal(component.documents()[0].status, 'Ready');
    assert.deepEqual(component.documents()[0].qualityFlags, ['ocr_used']);
    assert.equal(component.isAnalysing(component.documents()[0]), true);
    component.refreshPending(); // a ready CV is still followed until its analysis ends
    assert.equal(component.documents()[0].analysisStatus, 'Done');

    const input = { files: [new File(['x'], 'notes.txt')], value: 'notes.txt' } as unknown as HTMLInputElement;
    component.choose(input);
    assert.match(component.error()!, /PDF and DOCX/);
    component.choose({ files: [new File(['%PDF'], 'cv.pdf')], value: 'cv.pdf' } as unknown as HTMLInputElement);
    assert.deepEqual(calls[1], ['upload', 'cv.pdf']);

    globalThis.confirm = () => false;
    component.withdraw();
    assert.equal(calls.length, 2);
    globalThis.confirm = () => true;
    component.withdraw();
    assert.deepEqual(calls[2], ['withdraw']);
    assert.match(component.message()!, /1 CV/);
    assert.equal(component.canUpload(), false);
  } finally { injector.destroy(); }
});

test('a CV dropped on the upload panel is checked and uploaded', () => {
  const uploaded: string[] = [];
  const response = new Subject<unknown>();
  const injector = createEnvironmentInjector([{ provide: CvService, useValue: {
    consent: () => of({ form, consent: { formVersion: 'consent-v1', acceptedAt: '' }, consentCurrent: true, maxUploadBytes: 1000 }),
    list: () => of([]),
    upload: (file: File) => { uploaded.push(file.name); return response; }
  } }, { provide: PredictionService, useValue: {} }], Injector.NULL as any);
  const drag = (files: File[], types = ['Files']) => {
    const event = { dataTransfer: { files, types }, prevented: false, preventDefault() { this.prevented = true; } };
    return event as unknown as DragEvent & { prevented: boolean };
  };
  const pdf = new File(['%PDF'], 'cv.pdf');
  try {
    const component = runInInjectionContext(injector, () => new CandidateCvComponent());
    const text = drag([], ['text/plain']);
    component.dragOver(text);
    assert.deepEqual([text.prevented, component.dragging()], [false, false]);

    component.dragOver(drag([]));
    assert.equal(component.dragging(), true);
    component.dragLeave({ relatedTarget: {} } as DragEvent, { contains: () => true } as unknown as HTMLElement);
    assert.equal(component.dragging(), true); // still inside the panel, over a child element
    component.dragLeave({ relatedTarget: null } as DragEvent, { contains: () => false } as unknown as HTMLElement);
    assert.equal(component.dragging(), false);

    component.drop(drag([pdf, pdf]));
    assert.match(component.error()!, /one file/);
    component.drop(drag([new File(['x'], 'notes.txt')]));
    assert.match(component.error()!, /PDF and DOCX/);
    assert.deepEqual(uploaded, []);

    component.dragOver(drag([]));
    component.drop(drag([pdf]));
    assert.deepEqual([uploaded, component.dragging(), component.error()], [['cv.pdf'], false, null]);
    const second = drag([pdf]);
    component.drop(second); // the first upload is still running
    assert.deepEqual([second.prevented, uploaded.length], [true, 1]);
  } finally { injector.destroy(); }
});

test('admin page needs a purpose to read CVs and a complete, approved form to publish', () => {
  const read: unknown[][] = [];
  const published: unknown[][] = [];
  const draft: CvConsentForm = { ...form, version: 'consent-v1-draft', status: 'Draft', isActive: false, approvedBy: null,
    bodyVi: 'Do [Cần điền: tên] thực hiện; giữ {retention_months} tháng' };
  const injector = createEnvironmentInjector([FormBuilder, { provide: CvService, useValue: {
    summary: () => of({ documents: 0, byStatus: {}, bySource: {}, byPreprocessingVersion: {}, flags: {}, activeConsents: 0, participants: 0 }),
    consentForms: () => of([draft]),
    documents: (...args: unknown[]) => { read.push(args); return of([]); },
    publishConsentForm: (...args: unknown[]) => { published.push(args); return of({ ...draft, status: 'Published' }); }
  } }, { provide: PredictionService, useValue: {} }], Injector.NULL as any);
  try {
    const component = runInInjectionContext(injector, () => new CvAdminComponent());
    component.loadDocuments();
    assert.equal(read.length, 0);
    assert.match(component.error()!, /purpose/);
    component.purpose.set('quality_review');
    component.loadDocuments();
    assert.deepEqual(read, [['quality_review', null]]);

    assert.equal(component.selectedForm()?.version, 'consent-v1-draft');
    assert.equal(component.consentForm.controls.bodyVi.value, draft.bodyVi); // the template, token included
    assert.equal(component.placeholders(component.selectedForm()), true);
    component.publishForm();
    assert.equal(published.length, 0);
    globalThis.confirm = () => true;
    component.approvalForm.setValue({ approvedBy: 'Supervisor', approvalNotes: '' });
    component.publishForm();
    assert.deepEqual(published, [['consent-v1-draft', 'Supervisor', '']]);
  } finally { injector.destroy(); }
});
