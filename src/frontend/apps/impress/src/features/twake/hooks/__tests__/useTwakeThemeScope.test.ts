import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { useCunninghamTheme } from '@/cunningham';

import {
  TWAKE_THEME_ATTRIBUTE,
  useTwakeThemeScope,
} from '../useTwakeThemeScope';

describe('the scope of the Twake theme sheet', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('is set on <html> in a Twake build, and removed on unmount', () => {
    vi.stubEnv('NEXT_PUBLIC_TWAKE_PLATFORM', 'true');
    const { unmount } = renderHook(() => useTwakeThemeScope());

    expect(document.documentElement.hasAttribute(TWAKE_THEME_ATTRIBUTE)).toBe(
      true,
    );
    unmount();
    expect(document.documentElement.hasAttribute(TWAKE_THEME_ATTRIBUTE)).toBe(
      false,
    );
  });

  it('names the scheme of the Cunningham theme in data-theme, for the variables of twake-css', () => {
    vi.stubEnv('NEXT_PUBLIC_TWAKE_PLATFORM', 'true');
    const { unmount } = renderHook(() => useTwakeThemeScope());
    const scheme = () => document.documentElement.getAttribute('data-theme');

    expect(scheme()).toBe('light');
    act(() => useCunninghamTheme.getState().setTheme('dark'));
    expect(scheme()).toBe('dark');
    act(() => useCunninghamTheme.getState().setTheme('default'));
    expect(scheme()).toBe('light');

    // Without it, twake-css follows the scheme of the system
    act(() => useCunninghamTheme.getState().setTheme('dark'));
    unmount();
    expect(scheme()).toBe('light');
  });

  it('is not set outside a Twake build', () => {
    vi.stubEnv('NEXT_PUBLIC_TWAKE_PLATFORM', '');
    renderHook(() => useTwakeThemeScope());

    expect(document.documentElement.hasAttribute(TWAKE_THEME_ATTRIBUTE)).toBe(
      false,
    );
  });
});
