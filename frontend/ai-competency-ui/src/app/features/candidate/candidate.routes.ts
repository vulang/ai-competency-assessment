import { Routes } from '@angular/router';

import { candidateAuthGuard } from '../../core/auth/candidate-auth.guard';

export const CANDIDATE_ROUTES: Routes = [
  {
    path: 'register',
    loadComponent: () => import('./register/candidate-register.component').then(m => m.CandidateRegisterComponent)
  },
  {
    path: 'login',
    loadComponent: () => import('./login/candidate-login.component').then(m => m.CandidateLoginComponent)
  },
  {
    path: '',
    loadComponent: () => import('../../layouts/candidate-layout/candidate-layout.component').then(m => m.CandidateLayoutComponent),
    canActivate: [candidateAuthGuard],
    canActivateChild: [candidateAuthGuard],
    children: [
      {
        path: 'home',
        loadComponent: () => import('./home/candidate-home.component').then(m => m.CandidateHomeComponent)
      },
      {
        path: 'test/:sessionId',
        loadComponent: () => import('./test-runner/test-runner.component').then(m => m.TestRunnerComponent)
      },
      {
        path: 'results/:sessionId',
        loadComponent: () => import('./test-results/test-results.component').then(m => m.TestResultsComponent)
      },
      {
        path: 'adaptive-test/:sessionId',
        loadComponent: () => import('./adaptive-runner/adaptive-runner.component').then(m => m.AdaptiveRunnerComponent)
      },
      {
        path: 'cv',
        loadComponent: () => import('./cv/candidate-cv.component').then(m => m.CandidateCvComponent)
      },
      {
        path: 'cv/:id/profile',
        loadComponent: () => import('./cv-profile/cv-profile.component').then(m => m.CvProfileComponent)
      },
      {
        path: 'integration',
        loadComponent: () => import('./integration-report/integration-report.component').then(m => m.IntegrationReportComponent)
      },
      {
        path: 'usability',
        loadComponent: () => import('./usability/usability-survey.component').then(m => m.UsabilitySurveyComponent)
      },
      {
        path: 'competency-profile',
        loadComponent: () => import('./competency-profile/competency-profile.component').then(m => m.CompetencyProfileComponent)
      },
      {
        path: '',
        redirectTo: 'home',
        pathMatch: 'full'
      }
    ]
  }
];
