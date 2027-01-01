export type JobStatus = 'PENDING' | 'PROCESSING' | 'COMPLETED' | 'FAILED';

export interface JobRead {
  expires_at?: string | null;
  id: number;
  filename: string;
  status: JobStatus;
  progress: number;
  retry_count: number;
  max_retries: number;
  idempotency_key?: string | null;
  error_message?: string | null;
  created_at: string;
  updated_at: string;
}

export interface AccountUsage {
  active_jobs: number;
  retained_jobs: number;
  storage_bytes: number;
  reserved_bytes: number;
  storage_accounted: boolean;
  limits: { active_jobs: number; retained_jobs: number; storage_bytes: number; max_result_bytes: number; retention_days: number };
}

export interface JobListResponse {
  items: JobRead[];
  total: number;
  page: number;
  page_size: number;
}

export interface JobStatsResponse {
  queue_scope: 'account' | 'operator';
  total_jobs: number;
  status_counts: Record<JobStatus, number>;
  dlq_count: number;
  queue_name: string;
  sampled_at: string;
  queue_counts: { queued: number; active: number; scheduled: number; workers?: number } | null;
  queue_depth: number | null;
  queue_error: string | null;
  completed_per_minute: { minute: string; completed: number }[];
}

export interface JobProgressUpdate {
  job_id: number;
  status: JobStatus;
  progress: number;
  updated_at: string;
}

export class ApiError extends Error {
  readonly jobId?: number;
  constructor(message: string, jobId?: number) {
    super(message);
    this.jobId = jobId;
  }
}

export async function apiFetch(input: RequestInfo | URL, init: RequestInit = {}) {
  const headers = new Headers(init.headers);
  if (init.method && !['GET', 'HEAD', 'OPTIONS'].includes(init.method.toUpperCase())) headers.set('X-DistribuQueue', '1');
  const res = await fetch(input, { ...init, headers, credentials: 'same-origin', cache: 'no-store' });
  if (res.status === 401 && !String(input).includes('/account/login')) window.dispatchEvent(new Event('dtq:unauthorized'));
  return res;
}

const API_BASE = '/api/v1/jobs';

export const apiClient = {
  getUsage: async (): Promise<AccountUsage> => {
    const response = await apiFetch(`${API_BASE}/usage`);
    if (!response.ok) throw new Error('Unable to refresh account limits.');
    return response.json();
  },
  listJobs: async (page: number, status?: JobStatus): Promise<JobListResponse> => {
    const params = new URLSearchParams({ page: String(page), page_size: '20' });
    if (status) params.set('status', status);
    const res = await apiFetch(`${API_BASE}?${params}`);
    if (!res.ok) throw new Error('Failed to fetch jobs');
    return res.json();
  },
  uploadJob: async (file: File, idempotencyKey?: string): Promise<JobRead> => {
    const form = new FormData();
    form.append('file', file);
    if (idempotencyKey) form.append('idempotency_key', idempotencyKey);
    const res = await apiFetch(`${API_BASE}/upload`, { method: 'POST', body: form });
    if (!res.ok) {
      const error = await res.json().catch(() => null);
      throw new ApiError(typeof error?.detail === 'string' ? error.detail : error?.detail?.message || 'Failed to upload PDF', error?.detail?.job_id);
    }
    return res.json();
  },

  getJobStats: async (): Promise<JobStatsResponse> => {
    const res = await apiFetch(`${API_BASE}/stats`);
    if (!res.ok) throw new Error('Failed to fetch job stats');
    return res.json();
  },

  getDLQJobs: async (): Promise<JobRead[]> => {
    const res = await apiFetch(`${API_BASE}/dlq`);
    if (!res.ok) throw new Error('Failed to fetch DLQ jobs');
    return res.json();
  },

  getJob: async (jobId: number): Promise<JobRead> => {
    const res = await apiFetch(`${API_BASE}/${jobId}`);
    if (!res.ok) throw new Error('Failed to fetch job');
    return res.json();
  },

  deleteJob: async (jobId: number): Promise<{ job_id: number; cleanup_pending: boolean }> => {
    const res = await apiFetch(`${API_BASE}/${jobId}`, { method: 'DELETE' });
    if (!res.ok) {
      const error = await res.json().catch(() => null);
      throw new ApiError(typeof error?.detail === 'string' ? error.detail : 'Failed to delete job');
    }
    return res.json();
  },

  requeueJob: async (jobId: number): Promise<JobRead> => {
    const res = await apiFetch(`${API_BASE}/${jobId}/requeue`, {
      method: 'POST',
    });
    if (!res.ok) {
      const error = await res.json().catch(() => null);
      throw new ApiError(typeof error?.detail === 'string' ? error.detail : error?.detail?.message || 'Failed to requeue job', error?.detail?.job_id);
    }
    return res.json();
  },
};
