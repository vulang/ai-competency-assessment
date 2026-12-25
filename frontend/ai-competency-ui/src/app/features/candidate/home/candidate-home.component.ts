import { Component, OnInit, inject } from '@angular/core';
import { CommonModule } from '@angular/common';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { Router, RouterLink } from '@angular/router';
import { environment } from '../../../../environments/environment';
import { AuthService } from '../../../core/auth/auth.service';
import { FeatureService } from '../../../core/features/feature.service';

interface AvailableTest {
  id: number;
  title: string;
  durationMinutes: number;
  questionCount: number;
  passScore: number;
  isStandard: boolean;
}

interface PastTest {
  sessionId: string;
  examTitle: string;
  totalScore: number;
  passScore: number;
  endTime: string;
}

type LoadState = 'loading' | 'ready' | 'failed';
type StartTarget = 'standard' | 'adaptive' | number;

@Component({
  selector: 'app-candidate-home',
  standalone: true,
  imports: [CommonModule, RouterLink],
  templateUrl: './candidate-home.component.html',
  styleUrl: './candidate-home.component.scss'
})
export class CandidateHomeComponent implements OnInit {
  userName = 'Test Taker';
  standardTest?: AvailableTest;
  otherTests: AvailableTest[] = [];
  pastTests: PastTest[] = [];
  testsState: LoadState = 'loading';
  historyState: LoadState = 'loading';
  adaptiveTesting = false;
  starting: StartTarget | null = null;
  startError: { target: StartTarget; message: string } | null = null;

  private http = inject(HttpClient);
  private router = inject(Router);
  private authService = inject(AuthService);
  private features = inject(FeatureService);

  ngOnInit() {
    const user = this.authService.currentUser();
    if (user) {
      this.userName = user.name || user.username;
    }

    this.loadAvailableTests();
    this.loadPastTests();
    this.features.flags$.subscribe(flags => this.adaptiveTesting = flags.adaptiveTesting);
  }

  loadAvailableTests() {
    this.testsState = 'loading';
    this.http.get<AvailableTest[]>(`${environment.apiUrl}/api/candidate/tests/available`)
      .subscribe({
        next: tests => {
          this.standardTest = tests.find(test => test.isStandard);
          this.otherTests = tests.filter(test => test !== this.standardTest);
          this.testsState = 'ready';
        },
        error: err => {
          console.error('Failed to load tests', err);
          this.testsState = 'failed';
        }
      });
  }

  loadPastTests() {
    this.historyState = 'loading';
    this.http.get<PastTest[]>(`${environment.apiUrl}/api/candidate/tests/history`)
      .subscribe({
        next: history => {
          this.pastTests = history;
          this.historyState = 'ready';
        },
        error: err => {
          console.error('Failed to load history', err);
          this.historyState = 'failed';
        }
      });
  }

  startStandardTest() {
    this.start('standard', '/api/candidate/tests/start-standard', '/candidate/test');
  }

  startTest(examId: number) {
    this.start(examId, `/api/candidate/tests/${examId}/start`, '/candidate/test');
  }

  startAdaptiveTest() {
    this.start('adaptive', '/api/adaptivetests/start', '/candidate/adaptive-test');
  }

  private start(target: StartTarget, endpoint: string, runnerPath: string) {
    if (this.starting !== null) return;
    this.starting = target;
    this.startError = null;

    this.http.post<{ sessionId: string }>(`${environment.apiUrl}${endpoint}`, {})
      .subscribe({
        next: response => this.router.navigate([runnerPath, response.sessionId]),
        error: (err: HttpErrorResponse) => {
          console.error('Failed to start test', err);
          this.starting = null;
          this.startError = {
            target,
            message: target === 'standard' && err.status === 404
              ? 'The standard test has not been published yet. Please check back later.'
              : 'The test could not be started. Please try again.'
          };
        }
      });
  }
}
