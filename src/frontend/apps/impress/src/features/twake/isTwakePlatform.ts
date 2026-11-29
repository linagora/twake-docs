/** Docs runs in a Twake Workplace: set at build time, upstream builds leave it off. */
export const isTwakePlatform = () =>
  process.env.NEXT_PUBLIC_TWAKE_PLATFORM === 'true';
