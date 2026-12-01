import { useLayoutEffect } from 'react';

import { useCunninghamTheme } from '@/cunningham';

import { isTwakePlatform } from '../isTwakePlatform';

export const TWAKE_THEME_ATTRIBUTE = 'data-twake-theme';
// The attribute the variables of twake-css switch on
const TWAKE_SCHEME_ATTRIBUTE = 'data-theme';

/**
 * Every rule of the Twake theme sheet (FRONTEND_CSS_URL) hangs on this
 * attribute of <html>, set in a Twake build only: elsewhere the sheet, if
 * configured, does nothing. The scheme of the Cunningham theme is named in
 * data-theme too, and never removed: without it, twake-css follows the scheme
 * of the system instead of the one of Docs.
 */
export const useTwakeThemeScope = () => {
  const { theme } = useCunninghamTheme();

  useLayoutEffect(() => {
    if (!isTwakePlatform()) {
      return;
    }
    document.documentElement.setAttribute(TWAKE_THEME_ATTRIBUTE, '');
    return () =>
      document.documentElement.removeAttribute(TWAKE_THEME_ATTRIBUTE);
  }, []);

  useLayoutEffect(() => {
    if (!isTwakePlatform()) {
      return;
    }
    const root = document.documentElement;
    root.setAttribute(
      TWAKE_SCHEME_ATTRIBUTE,
      theme === 'dark' ? 'dark' : 'light',
    );
    return () => root.setAttribute(TWAKE_SCHEME_ATTRIBUTE, 'light');
  }, [theme]);
};
