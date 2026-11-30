import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import {
  CvAdminDetail, CvAdminDocument, CvAdminSummary, CvAuditEntry, CvConsentForm, CvConsentState, CvDetail, CvStatusView,
  CvSummary, SaveConsentForm
} from '../../models/cv.model';

@Injectable({ providedIn: 'root' })
export class CvService {
  private readonly http = inject(HttpClient);
  private readonly apiUrl = `${environment.apiUrl}/api/cv`;
  private readonly adminUrl = `${environment.apiUrl}/api/admin/cv`;

  // ── participant ──────────────────────────────────────────────────────────
  consent(): Observable<CvConsentState> {
    return this.http.get<CvConsentState>(`${this.apiUrl}/consent`);
  }

  giveConsent(version: string, confirmations: string[]): Observable<{ formVersion: string; acceptedAt: string }> {
    return this.http.post<{ formVersion: string; acceptedAt: string }>(`${this.apiUrl}/consent`, { version, confirmations });
  }

  withdraw(): Observable<{ deletedDocuments: number }> {
    return this.http.post<{ deletedDocuments: number }>(`${this.apiUrl}/consent/withdraw`, {});
  }

  upload(file: File): Observable<{ id: string; status: string }> {
    const body = new FormData();
    body.append('file', file, file.name);
    return this.http.post<{ id: string; status: string }>(this.apiUrl, body);
  }

  list(): Observable<CvSummary[]> {
    return this.http.get<CvSummary[]>(this.apiUrl);
  }

  status(id: string): Observable<CvStatusView> {
    return this.http.get<CvStatusView>(`${this.apiUrl}/${id}/status`);
  }

  get(id: string): Observable<CvDetail> {
    return this.http.get<CvDetail>(`${this.apiUrl}/${id}`);
  }

  delete(id: string): Observable<void> {
    return this.http.delete<void>(`${this.apiUrl}/${id}`);
  }

  // ── staff ────────────────────────────────────────────────────────────────
  summary(): Observable<CvAdminSummary> {
    return this.http.get<CvAdminSummary>(`${this.adminUrl}/summary`);
  }

  documents(purpose: string, status: string | null): Observable<CvAdminDocument[]> {
    return this.http.get<CvAdminDocument[]>(`${this.adminUrl}/documents`, { params: status ? { purpose, status } : { purpose } });
  }

  document(id: string, purpose: string): Observable<CvAdminDetail> {
    return this.http.get<CvAdminDetail>(`${this.adminUrl}/documents/${id}`, { params: { purpose } });
  }

  reprocess(id: string): Observable<{ id: string; status: string }> {
    return this.http.post<{ id: string; status: string }>(`${this.adminUrl}/documents/${id}/reprocess`, { purpose: 'data_management' });
  }

  audit(documentId: string | null): Observable<CvAuditEntry[]> {
    return this.http.get<CvAuditEntry[]>(`${this.adminUrl}/audit`, { params: documentId ? { documentId } : {} });
  }

  consentForms(): Observable<CvConsentForm[]> {
    return this.http.get<CvConsentForm[]>(`${this.adminUrl}/consent-forms`);
  }

  createConsentForm(request: SaveConsentForm): Observable<CvConsentForm> {
    return this.http.post<CvConsentForm>(`${this.adminUrl}/consent-forms`, request);
  }

  updateConsentForm(version: string, request: SaveConsentForm): Observable<CvConsentForm> {
    return this.http.put<CvConsentForm>(`${this.adminUrl}/consent-forms/${version}`, request);
  }

  publishConsentForm(version: string, approvedBy: string, approvalNotes: string): Observable<CvConsentForm> {
    return this.http.post<CvConsentForm>(`${this.adminUrl}/consent-forms/${version}/publish`, { approvedBy, approvalNotes });
  }
}
