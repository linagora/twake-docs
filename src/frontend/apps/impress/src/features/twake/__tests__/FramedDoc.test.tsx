import { fireEvent, render, screen } from '@testing-library/react';
import { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AppWrapper } from '@/tests/utils';

import { FramedDoc } from '../components/FramedDoc';

const ID = '0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d';
const URL = `https://docs.example.com/docs/${ID}/`;

const query = vi.hoisted(() => ({
  current: {},
}));

vi.mock('@/docs/doc-management', () => ({
  KEY_DOC: 'doc',
  useDoc: () => query.current,
  useDocStore: () => ({ setCurrentDoc: vi.fn() }),
  useTrans: () => ({ untitledDocument: 'Untitled document' }),
}));

vi.mock('@/docs/doc-editor/components/DocEditor', () => ({
  DocEditorContainer: ({
    docHeader,
    children,
  }: {
    docHeader: ReactNode;
    children: ReactNode;
  }) => (
    <div>
      {docHeader}
      {children}
    </div>
  ),
  DocCoreEditor: () => <div data-testid="editor" />,
}));

vi.mock('@/docs/doc-editor/hook/useCollaboration', () => ({
  useCollaboration: vi.fn(),
}));

vi.mock('@/docs/doc-share', () => ({
  ButtonAccessRequest: ({ docId }: { docId: string }) => (
    <button data-testid="access-request" data-doc={docId} />
  ),
}));

vi.mock('@/features/docs/doc-tree/', () => ({
  getDocChildren: vi.fn(),
  subPageToTree: vi.fn(),
}));

beforeEach(() => {
  query.current = {};
});

describe('a document framed by another app', () => {
  it('shows its title, its editor and opens it in a tab', () => {
    query.current = {
      data: {
        id: ID,
        title: 'Notes',
        abilities: { partial_update: true },
        deleted_at: null,
      },
    };
    const open = vi.spyOn(window, 'open').mockReturnValue(null);

    render(<FramedDoc id={ID} url={URL} />, { wrapper: AppWrapper });

    expect(screen.getByRole('heading', { name: 'Notes' })).toBeDefined();
    expect(screen.getByTestId('editor')).toBeDefined();
    fireEvent.click(screen.getByRole('button', { name: 'Open in a new tab' }));
    expect(open).toHaveBeenCalledWith(URL, '_blank', 'noopener');
    open.mockRestore();
  });

  it('offers to ask for access without an access', () => {
    query.current = { isError: true, error: { status: 403 } };

    render(<FramedDoc id={ID} url={URL} />, { wrapper: AppWrapper });

    expect(
      screen.getByText('Insufficient access rights to view the document.'),
    ).toBeDefined();
    expect(screen.getByTestId('access-request').dataset.doc).toBe(ID);
    expect(screen.queryByTestId('editor')).toBeNull();
  });

  it('says it cannot be opened on another error', () => {
    query.current = { isError: true, error: { status: 404 } };

    render(<FramedDoc id={ID} url={URL} />, { wrapper: AppWrapper });

    expect(
      screen.getByText('This document cannot be opened from here.'),
    ).toBeDefined();
  });
});
