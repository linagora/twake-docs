import { renderHook, waitFor } from '@testing-library/react';
import { type Mock, beforeEach, describe, expect, it, vi } from 'vitest';

import { useIntentService } from '../useIntentService';

interface Mocks {
  service: { notifyReadyToUse: Mock; throw: Mock };
  createService: Mock;
  auth: { authenticated: boolean; hasInitiallyLoaded: boolean };
  docsUnreachable: boolean;
  onPlatform: boolean;
}

const mocks = vi.hoisted<Mocks>(() => ({
  service: { notifyReadyToUse: vi.fn(), throw: vi.fn() },
  createService: vi.fn(),
  auth: { authenticated: true, hasInitiallyLoaded: true },
  docsUnreachable: false,
  onPlatform: true,
}));

vi.mock('cozy-interapp', () => ({
  Intents: class {
    createService = mocks.createService;
  },
}));

vi.mock('@/features/auth', () => ({
  useAuth: () => mocks.auth,
  useAuthQuery: () => ({ isError: mocks.docsUnreachable }),
}));

vi.mock('../../api/useTwakeSession', () => ({
  hasTriedRenewal: () => false,
  refreshURLOf: () => null,
  useTwakeSession: () => ({
    data: { workplace_fqdn: 'alice.example.com' },
    isFetched: true,
    error: null,
  }),
}));

vi.mock('../../components/PlatformProvider', () => ({
  usePlatform: () => ({ sdk: {}, status: 'ready' }),
}));

vi.mock('../../isTwakePlatform', () => ({
  isTwakePlatform: () => mocks.onPlatform,
}));

beforeEach(() => {
  mocks.service.notifyReadyToUse.mockReset();
  mocks.service.throw.mockReset();
  mocks.createService.mockReset().mockResolvedValue(mocks.service);
  mocks.auth = { authenticated: true, hasInitiallyLoaded: true };
  mocks.docsUnreachable = false;
  mocks.onPlatform = true;
});

describe('useIntentService', () => {
  it('serves the intent of the frame, checking its ancestors', async () => {
    const { result } = renderHook(() => useIntentService());

    await waitFor(() => expect(result.current.status).toBe('ready'));
    expect(mocks.createService).toHaveBeenCalledWith(null, window, {
      requireFrameAncestors: true,
    });
    expect(mocks.service.throw).not.toHaveBeenCalled();
  });

  it('says the sign-in page is ready to use', async () => {
    mocks.auth = { authenticated: false, hasInitiallyLoaded: true };

    const { result } = renderHook(() => useIntentService());

    await waitFor(() =>
      expect(mocks.service.notifyReadyToUse).toHaveBeenCalledOnce(),
    );
    expect(result.current.status).toBe('sign-in');
  });

  it('fails the intent when Docs cannot serve it', async () => {
    mocks.docsUnreachable = true;

    const { result } = renderHook(() => useIntentService());

    await waitFor(() => expect(mocks.service.throw).toHaveBeenCalledOnce());
    expect(result.current.status).toBe('failed');
  });

  it('leaves an intent the page served alone when Docs fails later', async () => {
    const { result, rerender } = renderHook(() => useIntentService());
    await waitFor(() => expect(result.current.status).toBe('ready'));

    mocks.docsUnreachable = true;
    rerender();
    await waitFor(() => expect(result.current.status).toBe('failed'));
    mocks.docsUnreachable = false;
    mocks.auth = { authenticated: false, hasInitiallyLoaded: true };
    rerender();

    await waitFor(() => expect(result.current.status).toBe('sign-in'));
    expect(mocks.service.throw).not.toHaveBeenCalled();
    expect(mocks.service.notifyReadyToUse).not.toHaveBeenCalled();
  });

  it('fails without a service when it could not be started', async () => {
    mocks.createService.mockRejectedValue(new Error('no intent'));

    const { result } = renderHook(() => useIntentService());

    await waitFor(() => expect(result.current.status).toBe('failed'));
  });
});
