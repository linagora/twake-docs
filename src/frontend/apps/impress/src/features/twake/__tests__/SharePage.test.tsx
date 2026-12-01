import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { AppWrapper } from '@/tests/utils';

import Page from '../../../pages/share';

const doc = vi.hoisted(() => ({ current: { id: 'd1', depth: 1 } }));
const flag = vi.hoisted(() => ({ on: true }));

vi.mock('cozy-interapp', () => ({
  Intents: class {
    createService = () =>
      Promise.resolve({
        getData: () => ({ externalId: 'd1' }),
        notifyReadyToUse: vi.fn(),
        cancel: vi.fn(),
        throw: vi.fn(),
      });
  },
}));

vi.mock('@/features/auth', () => ({
  useAuth: () => ({ authenticated: true, hasInitiallyLoaded: true }),
  useAuthQuery: () => ({ isError: false }),
}));

vi.mock('@/features/twake', () => ({
  hasTriedRenewal: () => false,
  isTwakePlatform: () => flag.on,
  refreshURLOf: () => null,
  usePlatform: () => ({ sdk: {}, status: 'ready', platformURL: 'https://w' }),
  useTwakeSession: () => ({
    data: { workplace_fqdn: 'w' },
    isFetched: true,
    error: null,
  }),
}));

vi.mock('@/docs/doc-management', () => ({
  KEY_DOC: 'doc',
  useDoc: () => ({ data: doc.current, isError: false }),
}));

vi.mock('@/features/docs/doc-share/components/DocShareModal', () => ({
  DocShareModal: ({ isRootDoc = true }: { isRootDoc?: boolean }) => (
    <div data-testid="share-modal" data-root={String(isRootDoc)} />
  ),
}));

describe('the share page framed by Drive', () => {
  it.each([
    [1, 'true'],
    [3, 'false'],
  ])(
    'tells the dialog whether a document of depth %i is a root',
    async (depth, isRoot) => {
      doc.current = { id: 'd1', depth };
      render(<Page />, { wrapper: AppWrapper });

      const modal = await screen.findByTestId('share-modal');
      expect(modal.dataset.root).toBe(isRoot);
    },
  );

  it('says the document cannot be shared outside a Twake build', () => {
    flag.on = false;
    render(<Page />, { wrapper: AppWrapper });

    expect(screen.queryByTestId('share-modal')).toBeNull();
    expect(
      screen.getByText('This document cannot be shared from here.'),
    ).toBeDefined();
    flag.on = true;
  });
});
