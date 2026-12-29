import { render, waitFor } from '@testing-library/react';
import fetchMock from 'fetch-mock';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppWrapper } from '@/tests/utils';

import Page from '../../../pages/docs/new';

const search = vi.hoisted(() => ({ current: '' }));
const replace = vi.hoisted(() => vi.fn());
const ready = vi.hoisted(() => ({ current: true }));

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(search.current),
}));

vi.mock('next/router', () => ({
  useRouter: () => ({ replace, isReady: ready.current }),
}));

vi.mock('@/features/auth', async () => ({
  ...(await vi.importActual('@/features/auth')),
  useAuth: () => ({ authenticated: true }),
}));

const API = 'http://test.jest/api/v1.0/';
const SESSION = `begin:${API}twake/session/`;
const REFRESH = `${API}authenticate/?silent=true`;

describe('/docs/new', () => {
  beforeEach(() => {
    vi.stubEnv('NEXT_PUBLIC_TWAKE_PLATFORM', 'true');
    fetchMock.mockGlobal();
    fetchMock.post(`${API}documents/`, { id: 'plain' });
    fetchMock.post(`${API}twake/documents/`, { id: 'placed' });
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    fetchMock.hardReset();
    replace.mockClear();
    ready.current = true;
  });

  it.each([
    [
      'in the folder chosen in Drive',
      'instance=a.example&dir_id=d',
      'twake/documents/',
      '/docs/placed',
    ],
    ['without any parameter', '', 'documents/', '/docs/plain'],
  ])(
    'creates %s only once the router has read the address',
    async (_name, params, path, doc) => {
      fetchMock.get(SESSION, {
        sub: 'alice',
        id_token: 'jwt',
        workplace_fqdn: 'alice.example',
      });
      // Before the router is ready, the query is empty
      ready.current = false;
      search.current = '';
      const { rerender } = render(<Page />, { wrapper: AppWrapper });
      await waitFor(() =>
        expect(fetchMock.callHistory.called(SESSION)).toBe(true),
      );
      await new Promise((resolve) => setTimeout(resolve, 50));
      expect(
        fetchMock.callHistory.calls(`begin:${API}`).map((c) => c.url),
      ).toEqual([expect.stringContaining('twake/session/')]);

      ready.current = true;
      search.current = params;
      rerender(<Page />);

      await waitFor(() => expect(replace).toHaveBeenCalledWith(doc));
      expect(fetchMock.callHistory.calls(`${API}${path}`)).toHaveLength(1);
      expect(fetchMock.callHistory.calls(`begin:${API}`)).toHaveLength(2);
    },
  );

  it.each([
    ['a placed document', 'instance=a.example&dir_id=d', 'twake/documents/'],
    ['a plain document', '', 'documents/'],
  ])(
    'creates %s only once the session has no renewal to follow',
    async (_name, params, path) => {
      search.current = params;
      fetchMock.get(SESSION, {
        status: 401,
        body: { refresh_url: REFRESH },
      });

      render(<Page />, { wrapper: AppWrapper });

      await waitFor(() =>
        expect(fetchMock.callHistory.called(SESSION)).toBe(true),
      );
      await new Promise((resolve) => setTimeout(resolve, 50));
      expect(fetchMock.callHistory.called(`${API}${path}`)).toBe(false);
    },
  );

  it('creates once the session is read', async () => {
    search.current = 'instance=a.example&dir_id=d';
    fetchMock.get(SESSION, {
      sub: 'alice',
      id_token: 'jwt',
      workplace_fqdn: 'alice.example',
    });

    render(<Page />, { wrapper: AppWrapper });

    await waitFor(() => expect(replace).toHaveBeenCalledWith('/docs/placed'));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(fetchMock.callHistory.calls(`${API}twake/documents/`)).toHaveLength(
      1,
    );
    expect(replace).toHaveBeenCalledTimes(1);
  });

  it('creates without reading any session in a build outside Twake', async () => {
    vi.unstubAllEnvs();
    search.current = '';

    render(<Page />, { wrapper: AppWrapper });

    await waitFor(() => expect(replace).toHaveBeenCalledWith('/docs/plain'));
    expect(fetchMock.callHistory.called(SESSION)).toBe(false);
  });

  it('leaves the link settings of the address aside on the platform (LNK-05)', async () => {
    search.current = 'link-reach=public&link-role=editor';
    fetchMock.get(SESSION, {
      sub: 'alice',
      id_token: 'jwt',
      workplace_fqdn: 'alice.example',
    });
    fetchMock.put(`${API}documents/plain/link-configuration/`, {});

    render(<Page />, { wrapper: AppWrapper });

    await waitFor(() => expect(replace).toHaveBeenCalledWith('/docs/plain'));
    expect(
      fetchMock.callHistory.called(`${API}documents/plain/link-configuration/`),
    ).toBe(false);
  });

  it('creates as before off the platform, where the session is not found', async () => {
    search.current = '';
    fetchMock.get(SESSION, 404);

    render(<Page />, { wrapper: AppWrapper });

    await waitFor(() => expect(replace).toHaveBeenCalledWith('/docs/plain'));
  });
});
