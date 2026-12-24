import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import {
  CvProfile, ModelBundle, ModelSyncResult, PredictionDetail, PredictionFeedback, PredictionFilter, PredictionRow, PredictionSummary
} from '../../models/prediction.model';

@Injectable({ providedIn: 'root' })
export class PredictionService {
  private readonly http = inject(HttpClient);
  private readonly apiUrl = `${environment.apiUrl}/api/cv`;
  private readonly adminUrl = `${environment.apiUrl}/api/admin/cv`;

  // ── participant ──────────────────────────────────────────────────────────
  profile(cvId: string): Observable<CvProfile> {
    return this.http.get<CvProfile>(`${this.apiUrl}/${cvId}/profile`);
  }

  analyze(cvId: string): Observable<{ status: string }> {
    return this.http.post<{ status: string }>(`${this.apiUrl}/${cvId}/analyze`, {});
  }

  // ── staff ────────────────────────────────────────────────────────────────
  summary(): Observable<PredictionSummary> {
    return this.http.get<PredictionSummary>(`${this.adminUrl}/predictions/summary`);
  }

  predictions(purpose: string, filter: PredictionFilter): Observable<PredictionRow[]> {
    const chosen = Object.fromEntries(Object.entries(filter).filter(([, value]) => value));
    return this.http.get<PredictionRow[]>(`${this.adminUrl}/predictions`, { params: { purpose, ...chosen } });
  }

  prediction(id: string, purpose: string): Observable<PredictionDetail> {
    return this.http.get<PredictionDetail>(`${this.adminUrl}/predictions/${id}`, { params: { purpose } });
  }

  saveFeedback(id: string, group: string, level: number, note: string): Observable<PredictionFeedback> {
    return this.http.put<PredictionFeedback>(`${this.adminUrl}/predictions/${id}/feedback`, { group, level, note });
  }

  requestAnalysis(documentId: string): Observable<{ id: string; status: string }> {
    return this.http.post<{ id: string; status: string }>(`${this.adminUrl}/documents/${documentId}/analyze`, {});
  }

  models(): Observable<ModelBundle[]> {
    return this.http.get<ModelBundle[]>(`${this.adminUrl}/models`);
  }

  syncModels(): Observable<ModelSyncResult> {
    return this.http.post<ModelSyncResult>(`${this.adminUrl}/models/sync`, {});
  }

  activateModel(version: string): Observable<{ version: string; previous: string | null }> {
    return this.http.post<{ version: string; previous: string | null }>(`${this.adminUrl}/models/${version}/activate`, {});
  }
}
