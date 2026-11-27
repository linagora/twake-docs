import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';

import { useCunninghamTheme } from '@/cunningham';

import { useCssColorTokens } from '../useCssColorTokens';

describe('the colours read in JavaScript', () => {
  beforeEach(() => {
    act(() => useCunninghamTheme.getState().setTheme('default'));
  });

  it('point to the Cunningham variables, again after a change of theme', () => {
    const { unmount } = renderHook(() => useCssColorTokens(true));

    expect(useCunninghamTheme.getState().colorsTokens['brand-600']).toBe(
      'var(--c--globals--colors--brand-600)',
    );

    act(() => useCunninghamTheme.getState().setTheme('dark'));

    const { colorsTokens } = useCunninghamTheme.getState();
    expect(colorsTokens['gray-100']).toBe(
      'var(--c--globals--colors--gray-100)',
    );
    expect(
      Object.values(colorsTokens).every((value) => value?.startsWith('var(')),
    ).toBe(true);
    unmount();
  });

  it('keep the values of the build off the platform', () => {
    const { unmount } = renderHook(() => useCssColorTokens(false));

    act(() => useCunninghamTheme.getState().setTheme('dark'));

    expect(useCunninghamTheme.getState().colorsTokens['brand-600']).toMatch(
      /^#/,
    );
    unmount();
  });
});
