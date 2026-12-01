import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import fetchMock from 'fetch-mock';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { Doc } from '@/docs/doc-management';
import { ConfirmationLeaveModal } from '@/docs/doc-share/components/ConfirmationLeaveModal';
import { AppWrapper } from '@/tests/utils';

vi.mock('next/router', () => ({
  useRouter: () => ({ push: vi.fn(), pathname: '/docs/d' }),
}));

const API = 'http://test.jest/api/v1.0/';
const doc = {
  id: 'd',
  title: 'Plan',
  abilities: { leave: true },
} as unknown as Doc;

describe('leaving a document a grant gives (MBR-11, MBR-12)', () => {
  beforeEach(() => fetchMock.mockGlobal());
  afterEach(() => fetchMock.hardReset());

  it('names the drive that gives it, and offers no second try', async () => {
    fetchMock.post(`${API}documents/d/leave/`, {
      status: 403,
      body: { code: 'held_by_grant', grants: ['Équipe'] },
    });
    const onClose = vi.fn();

    render(<ConfirmationLeaveModal doc={doc} onClose={onClose} />, {
      wrapper: AppWrapper,
    });
    await userEvent.click(
      screen.getByRole('button', { name: 'Confirm leaving the document' }),
    );

    await waitFor(() =>
      expect(
        screen.getByText(/This access comes from Équipe/),
      ).toBeInTheDocument(),
    );
    expect(
      screen.queryByRole('button', { name: 'Confirm leaving the document' }),
    ).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
});
