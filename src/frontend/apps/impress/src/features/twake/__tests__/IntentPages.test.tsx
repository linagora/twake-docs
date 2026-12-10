import { render, screen, waitFor } from '@testing-library/react';
import { ReactNode } from 'react';
import { type Mock, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppWrapper } from '@/tests/utils';

import CreatePage from '../../../pages/create';
import OpenPage from '../../../pages/open';
import { docIdOf } from '../docIdOf';

const ID = '0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d';

interface IntentState {
  status: string;
  service?: unknown;
}

interface Mocks {
  state: { current: IntentState };
  create: Mock;
}

type Handler = (url: string) => void;
const { routerEvents } = vi.hoisted(() => {
  const handlers = new Map<string, Set<Handler>>();
  return {
    routerEvents: {
      on: (name: string, handler: Handler) => {
        handlers.set(name, (handlers.get(name) ?? new Set()).add(handler));
      },
      off: (name: string, handler: Handler) => {
        handlers.get(name)?.delete(handler);
      },
      emit: (name: string, url?: string) =>
        handlers.get(name)?.forEach((handler) => handler(url ?? '')),
    },
  };
});

const mocks = vi.hoisted<Mocks>(() => ({
  state: { current: { status: 'loading' } },
  create: vi.fn(),
}));

vi.mock('next/router', () => ({
  useRouter: () => ({ events: routerEvents }),
}));

vi.mock('@/features/twake/components/FramedDoc', () => ({
  FramedDoc: ({ id, url }: { id: string; url: string }) => (
    <div data-testid="framed-doc" data-id={id} data-url={url} />
  ),
}));

vi.mock('@/features/twake', async () => ({
  docIdOf: (await import('../docIdOf')).docIdOf,
  useIntentService: () => mocks.state.current,
  createDocWithContent: mocks.create,
  FramedMessage: ({ children }: { children: ReactNode }) => <p>{children}</p>,
  FramedSignIn: () => <p>sign in</p>,
}));

const serviceWith = (data: unknown) => ({
  getData: () => data,
  notifyReadyToUse: vi.fn(),
  terminate: vi.fn(),
  throw: vi.fn(),
});

beforeEach(() => {
  mocks.create.mockReset();
});

describe('the create page framed by another app', () => {
  it('creates the document with the content and gives back its address', async () => {
    const service = serviceWith({ title: 'Notes', content: '# Notes' });
    mocks.state.current = { status: 'ready', service };
    mocks.create.mockResolvedValue({ id: ID });

    render(<CreatePage />, { wrapper: AppWrapper });

    await waitFor(() =>
      expect(service.terminate).toHaveBeenCalledWith({
        id: ID,
        url: `${window.location.origin}/docs/${ID}/`,
      }),
    );
    expect(mocks.create).toHaveBeenCalledWith({
      title: 'Notes',
      content: '# Notes',
    });
  });

  it('fails the intent when the creation fails', async () => {
    const service = serviceWith({ content: 'x' });
    mocks.state.current = { status: 'ready', service };
    mocks.create.mockRejectedValue(new Error('down'));

    render(<CreatePage />, { wrapper: AppWrapper });

    expect(
      await screen.findByText('This document cannot be created from here.'),
    ).toBeDefined();
    expect(service.throw).toHaveBeenCalled();
    expect(service.terminate).not.toHaveBeenCalled();
  });

  it('fails the intent without a content', async () => {
    const service = serviceWith({ title: 'Empty' });
    mocks.state.current = { status: 'ready', service };

    render(<CreatePage />, { wrapper: AppWrapper });

    expect(
      await screen.findByText('This document cannot be created from here.'),
    ).toBeDefined();
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it('asks to sign in in a tab without a session', () => {
    mocks.state.current = { status: 'sign-in' };

    render(<CreatePage />, { wrapper: AppWrapper });

    expect(screen.getByText('sign in')).toBeDefined();
  });
});

describe('the open page framed by another app', () => {
  it('shows the document named by the address, alone', async () => {
    const service = serviceWith({
      url: `${window.location.origin}/docs/${ID.toUpperCase()}`,
    });
    mocks.state.current = { status: 'ready', service };

    render(<OpenPage />, { wrapper: AppWrapper });

    const framed = await screen.findByTestId('framed-doc');
    expect(framed.dataset.id).toBe(ID);
    expect(framed.dataset.url).toBe(`${window.location.origin}/docs/${ID}/`);
    expect(service.notifyReadyToUse).toHaveBeenCalled();
  });

  it('opens another document in a tab and keeps the frame on its document', async () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const service = serviceWith({
      url: `${window.location.origin}/docs/${ID}/`,
    });
    mocks.state.current = { status: 'ready', service };
    render(<OpenPage />, { wrapper: AppWrapper });
    await screen.findByTestId('framed-doc');

    expect(() =>
      routerEvents.emit('routeChangeStart', '/docs/other-document/'),
    ).toThrow();

    expect(open).toHaveBeenCalledWith(
      `${window.location.origin}/docs/other-document/`,
      '_blank',
      'noopener',
    );
    expect(screen.getByTestId('framed-doc').dataset.id).toBe(ID);
    open.mockRestore();
  });

  it('refuses the address of another site', async () => {
    const service = serviceWith({
      url: `https://elsewhere.example.com/docs/${ID}/`,
    });
    mocks.state.current = { status: 'ready', service };

    render(<OpenPage />, { wrapper: AppWrapper });

    expect(
      await screen.findByText('This document cannot be opened from here.'),
    ).toBeDefined();
    expect(service.throw).toHaveBeenCalled();
    expect(screen.queryByTestId('framed-doc')).toBeNull();
  });
});

describe('docIdOf', () => {
  const origin = 'https://docs.example.com';

  it.each([
    [`${origin}/docs/${ID}/`, ID],
    [`${origin}/docs/${ID.toUpperCase()}`, ID],
    [`${origin}/docs/${ID}/?x=1#h`, ID],
    [`${origin}/docs/not-an-id/`, null],
    [`${origin}/share/${ID}/`, null],
    [`https://evil.example.com/docs/${ID}/`, null],
    ['not a url', null],
    [42, null],
  ])('reads %s as %s', (url, id) => {
    expect(docIdOf(url, origin)).toBe(id);
  });
});
