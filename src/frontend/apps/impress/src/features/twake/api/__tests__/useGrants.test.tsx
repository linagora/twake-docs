import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import fetchMock from 'fetch-mock';
import { PropsWithChildren } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { Role } from '@/docs/doc-management';

import { useDeleteGrant, useUpdateGrant } from '../useGrants';
import { KEY_MANAGED_ACCESSES } from '../useManagedAccesses';

const GRANT_URL = 'http://test.jest/api/v1.0/twake/documents/d1/grants/g1/';

describe('the managed accesses after a change of grant', () => {
  const queryClient = new QueryClient();
  const wrapper = ({ children }: PropsWithChildren) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );

  beforeEach(() => {
    fetchMock.mockGlobal();
  });
  afterEach(() => {
    fetchMock.hardReset();
    vi.restoreAllMocks();
  });

  it('are refetched after a role change', async () => {
    fetchMock.patch(GRANT_URL, { id: 'g1' });
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const { result } = renderHook(() => useUpdateGrant(), { wrapper });

    await act(() =>
      result.current.mutateAsync({
        docId: 'd1',
        grantId: 'g1',
        role: Role.EDITOR,
      }),
    );

    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({
        queryKey: [KEY_MANAGED_ACCESSES],
      }),
    );
  });

  it('are refetched after a removal', async () => {
    fetchMock.delete(GRANT_URL, 204);
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
    const { result } = renderHook(() => useDeleteGrant(), { wrapper });

    await act(() => result.current.mutateAsync({ docId: 'd1', grantId: 'g1' }));

    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({
        queryKey: [KEY_MANAGED_ACCESSES],
      }),
    );
  });
});
