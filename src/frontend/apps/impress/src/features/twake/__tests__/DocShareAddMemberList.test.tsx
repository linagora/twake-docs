import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import fetchMock from 'fetch-mock';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { Doc } from '@/docs/doc-management';
import { Invitee, KEY_MANAGED_ACCESSES } from '@/features/twake';
import { AppWrapper } from '@/tests/utils';

import { DocShareAddMemberList } from '../../docs/doc-share/components/DocShareAddMemberList';

vi.mock('../components/PlatformProvider', async () => ({
  ...(await vi.importActual('../components/PlatformProvider')),
  usePlatform: () => ({ sdk: null, status: 'ready', platformURL: 'https://w' }),
}));

const toast = vi.hoisted(() => vi.fn());

vi.mock('@/hooks', async () => ({
  ...(await vi.importActual('@/hooks')),
  useToast: () => ({ toast }),
}));

const group: Invitee = {
  id: 'group:g',
  email: '',
  full_name: 'RH',
  group: { id: 'g', memberCount: 3, organizationId: 'acme', externalId: 'rh' },
} as Invitee;

describe('DocShareAddMemberList on the platform', () => {
  beforeEach(() => {
    fetchMock.mockGlobal();
  });
  afterEach(() => {
    fetchMock.hardReset();
    vi.restoreAllMocks();
  });

  it('refetches the managed accesses once a group is shared', async () => {
    fetchMock.post('http://test.jest/api/v1.0/twake/documents/d1/grants/', {
      id: 'g1',
    });
    const queryClient = new QueryClient();
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');

    render(
      <QueryClientProvider client={queryClient}>
        <DocShareAddMemberList
          doc={{ id: 'd1', abilities: { accesses_manage: true } } as Doc}
          selectedUsers={[group]}
        />
      </QueryClientProvider>,
      { wrapper: AppWrapper },
    );
    fireEvent.click(screen.getByTestId('doc-share-invite-button'));

    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({
        queryKey: [KEY_MANAGED_ACCESSES],
      }),
    );
    expect(toast).not.toHaveBeenCalled();
  });
});
