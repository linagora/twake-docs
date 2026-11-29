import { render, screen, waitFor } from '@testing-library/react';
import fetchMock from 'fetch-mock';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppWrapper } from '@/tests/utils';

import { PlatformProvider, usePlatform } from '../components/PlatformProvider';

vi.mock('@/features/auth', () => ({
  useAuth: () => ({ authenticated: true }),
}));

const SESSION = 'begin:http://test.jest/api/v1.0/twake/session/';

const Status = () => {
  const { status, sdk, platformURL } = usePlatform();
  return <p data-testid="platform">{`${status} ${sdk} ${platformURL}`}</p>;
};

describe('PlatformProvider', () => {
  beforeEach(() => {
    fetchMock.mockGlobal();
    fetchMock.get(SESSION, {
      sub: 'alice',
      id_token: null,
      workplace_fqdn: null,
    });
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    fetchMock.hardReset();
  });

  it('stays inert outside a Twake Workplace', async () => {
    render(
      <PlatformProvider>
        <Status />
      </PlatformProvider>,
      { wrapper: AppWrapper },
    );

    expect(screen.getByTestId('platform').textContent).toBe('off null null');
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(fetchMock.callHistory.called(SESSION)).toBe(false);
  });

  it('reads the session in a Twake Workplace', async () => {
    vi.stubEnv('NEXT_PUBLIC_TWAKE_PLATFORM', 'true');
    render(
      <PlatformProvider>
        <Status />
      </PlatformProvider>,
      { wrapper: AppWrapper },
    );

    await waitFor(() =>
      expect(fetchMock.callHistory.called(SESSION)).toBe(true),
    );
  });
});
