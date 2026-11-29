import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { Doc } from '@/docs/doc-management';
import { KEY_MANAGED_ACCESSES } from '@/features/twake';
import { AppWrapper } from '@/tests/utils';

import { DocShareModal } from '../../docs/doc-share/components/DocShareModal';

vi.mock('@/core', () => ({ useConfig: () => ({ data: undefined }) }));

vi.mock('@/features/twake', async () => ({
  ...(await vi.importActual('@/features/twake')),
  usePlatform: () => ({ sdk: null, status: 'ready', platformURL: 'https://w' }),
  useSuggestions: () => ({ data: [] }),
}));

vi.mock('../../docs/doc-share/components/DocVisibility', () => ({
  DocVisibility: () => null,
}));

vi.mock('../../docs/doc-share/api', async () => ({
  ...(await vi.importActual('../../docs/doc-share/api')),
  useDocAccesses: () => ({ data: [] }),
  useUsers: () => ({ data: undefined }),
}));

describe('DocShareModal', () => {
  it('refetches the managed accesses when it opens', async () => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe = vi.fn();
        unobserve = vi.fn();
        disconnect = vi.fn();
      },
    );
    const queryClient = new QueryClient();
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries');

    render(
      <QueryClientProvider client={queryClient}>
        <DocShareModal
          doc={
            {
              id: 'd1',
              abilities: { accesses_manage: true, accesses_view: true },
            } as Doc
          }
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
      { wrapper: AppWrapper },
    );

    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({
        queryKey: [KEY_MANAGED_ACCESSES],
      }),
    );
  });
});
