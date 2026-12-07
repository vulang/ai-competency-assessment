import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import {
  AdjudicationRequest, AnnotationDocument, AnnotationRow, AnnotationSummary, PiiTypeResult, PiiVerification, RunResult
} from '../../models/annotation.model';

/** Phase 4 annotation API: LLM runs, adjudication, test-set review, PII verification and export. */
@Injectable({ providedIn: 'root' })
export class AnnotationService {
  private readonly http = inject(HttpClient);
  private readonly url = `${environment.apiUrl}/api/admin/annotation`;

  summary(): Observable<AnnotationSummary> {
    return this.http.get<AnnotationSummary>(`${this.url}/summary`);
  }

  run(sources: string[], rerun: boolean, documentIds?: string[]): Observable<RunResult> {
    return this.http.post<RunResult>(`${this.url}/runs`, { sources, rerun, documentIds });
  }

  documents(purpose: string, state: string | null, source: string | null): Observable<AnnotationRow[]> {
    const params: Record<string, string> = { purpose };
    if (state) params['state'] = state;
    if (source) params['source'] = source;
    return this.http.get<AnnotationRow[]>(`${this.url}/documents`, { params });
  }

  document(id: string, purpose: string): Observable<AnnotationDocument> {
    return this.http.get<AnnotationDocument>(`${this.url}/documents/${id}`, { params: { purpose } });
  }

  adjudicate(id: string, group: string, request: AdjudicationRequest): Observable<unknown> {
    return this.http.put(`${this.url}/documents/${id}/groups/${group}`, request);
  }

  removeAdjudication(id: string, group: string): Observable<void> {
    return this.http.delete<void>(`${this.url}/documents/${id}/groups/${group}`);
  }

  requestReview(documentIds: string[], reason = 'test_split'): Observable<{ added: number; alreadyRequested: number; unknown: number }> {
    return this.http.post<{ added: number; alreadyRequested: number; unknown: number }>(`${this.url}/review-requests`, { documentIds, reason });
  }

  piiVerifications(): Observable<PiiVerification[]> {
    return this.http.get<PiiVerification[]>(`${this.url}/pii-verifications`);
  }

  recordPiiVerification(preprocessingVersion: string, documents: number, byType: Record<string, PiiTypeResult>, notes: string)
    : Observable<{ passed: boolean; failing: string[]; tooFewDocuments: boolean }> {
    return this.http.post<{ passed: boolean; failing: string[]; tooFewDocuments: boolean }>(`${this.url}/pii-verifications`,
      { preprocessingVersion, documents, byType, notes });
  }

  export(sources: string): Observable<Blob> {
    return this.http.get(`${this.url}/export`, { params: { purpose: 'research_analysis', sources }, responseType: 'blob' });
  }
}
