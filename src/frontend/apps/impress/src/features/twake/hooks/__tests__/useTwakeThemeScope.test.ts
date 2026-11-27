import { renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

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

  it('is not set outside a Twake build', () => {
    vi.stubEnv('NEXT_PUBLIC_TWAKE_PLATFORM', '');
    renderHook(() => useTwakeThemeScope());

    expect(document.documentElement.hasAttribute(TWAKE_THEME_ATTRIBUTE)).toBe(
      false,
    );
  });
});
