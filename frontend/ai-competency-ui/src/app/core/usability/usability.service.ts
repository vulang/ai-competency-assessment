import { Injectable, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable } from 'rxjs';
import { environment } from '../../../environments/environment';
import { UsabilityAnswers, UsabilityState, UsabilitySummary } from '../../models/usability.model';

@Injectable({ providedIn: 'root' })
export class UsabilityService {
  private readonly http = inject(HttpClient);
  private readonly url = `${environment.apiUrl}/api/usability`;
  private readonly adminUrl = `${environment.apiUrl}/api/admin/usability`;

  mine(): Observable<UsabilityState> {
    return this.http.get<UsabilityState>(this.url);
  }

  save(answers: UsabilityAnswers): Observable<void> {
    return this.http.put<void>(this.url, answers);
  }

  remove(): Observable<void> {
    return this.http.delete<void>(this.url);
  }

  summary(): Observable<UsabilitySummary> {
    return this.http.get<UsabilitySummary>(`${this.adminUrl}/summary`);
  }

  export(): Observable<Blob> {
    return this.http.get(`${this.adminUrl}/export`, { responseType: 'blob' });
  }
}
