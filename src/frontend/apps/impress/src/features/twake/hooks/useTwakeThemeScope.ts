import { useLayoutEffect } from 'react';

import { isTwakePlatform } from '../isTwakePlatform';

export const TWAKE_THEME_ATTRIBUTE = 'data-twake-theme';

/**
 * Every rule of the Twake theme sheet (FRONTEND_CSS_URL) hangs on this
 * attribute of <html>, set in a Twake build only: elsewhere the sheet, if
 * configured, does nothing.
 */
export const useTwakeThemeScope = () => {
  useLayoutEffect(() => {
    if (!isTwakePlatform()) {
      return;
    }
    document.documentElement.setAttribute(TWAKE_THEME_ATTRIBUTE, '');
    return () =>
      document.documentElement.removeAttribute(TWAKE_THEME_ATTRIBUTE);
  }, []);
};
