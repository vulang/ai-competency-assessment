import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { IntegrationCase, IntegrationReportResponse, IntegrationSummary } from '../../models/integration.model';

@Injectable({ providedIn: 'root' })
export class IntegrationService {
  private readonly http = inject(HttpClient);
  private readonly adminUrl = `${environment.apiUrl}/api/admin/integration`;

  report(): Observable<IntegrationReportResponse> {
    return this.http.get<IntegrationReportResponse>(`${environment.apiUrl}/api/integration/report`);
  }

  summary(): Observable<IntegrationSummary> {
    return this.http.get<IntegrationSummary>(`${this.adminUrl}/summary`);
  }

  cases(purpose: string): Observable<IntegrationCase[]> {
    return this.http.get<IntegrationCase[]>(`${this.adminUrl}/cases`, { params: { purpose } });
  }

  export(): Observable<Blob> {
    return this.http.get(`${this.adminUrl}/export`, { responseType: 'blob' });
  }
}
