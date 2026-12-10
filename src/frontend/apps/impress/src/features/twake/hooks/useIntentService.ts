import { type IntentServiceAPI, Intents } from 'cozy-interapp';
import { useEffect, useRef, useState } from 'react';

import { useAuth, useAuthQuery } from '@/features/auth';

import {
  hasTriedRenewal,
  refreshURLOf,
  useTwakeSession,
} from '../api/useTwakeSession';
import { usePlatform } from '../components/PlatformProvider';
import { isTwakePlatform } from '../isTwakePlatform';

export type IntentServiceState =
  | { status: 'loading' }
  | { status: 'sign-in' }
  | { status: 'failed' }
  | { status: 'ready'; service: IntentServiceAPI };

/**
 * The service side of a cozy intent framed by another app of the Workplace,
 * once the user has a session of Docs and the platform is signed in.
 *
 * The client app waits for the service to be ready to use: a sign-in page
 * says so, a failure throws, whenever the service could be started. Without
 * a session of Docs it cannot be: the platform has no token to read the
 * intent with.
 */
export const useIntentService = (): IntentServiceState => {
  const { sdk, status } = usePlatform();
  const { authenticated, hasInitiallyLoaded } = useAuth();
  const { isError: docsUnreachable } = useAuthQuery();
  const {
    data: session,
    isFetched: sessionFetched,
    error: sessionError,
  } = useTwakeSession(authenticated);
  const expired = !!refreshURLOf(sessionError);
  const mustRenew = expired && hasTriedRenewal();
  const [service, setService] = useState<IntentServiceAPI | null>(null);
  const [failed, setFailed] = useState(false);
  const started = useRef(false);
  const told = useRef(false);

  useEffect(() => {
    if (!sdk || status !== 'ready' || started.current) {
      return;
    }
    started.current = true;
    new Intents({ client: sdk })
      .createService(null, window, { requireFrameAncestors: true })
      .then(setService)
      .catch(() => setFailed(true));
  }, [sdk, status]);

  const offPlatform =
    !isTwakePlatform() || (sessionFetched && !session?.workplace_fqdn);
  const state: IntentServiceState['status'] = docsUnreachable
    ? 'failed'
    : expired && !mustRenew
      ? 'loading'
      : (hasInitiallyLoaded && !authenticated) || mustRenew
        ? 'sign-in'
        : failed || offPlatform || status === 'failed'
          ? 'failed'
          : service
            ? 'ready'
            : 'loading';

  useEffect(() => {
    if (!service || told.current) {
      return;
    }
    // Once ready, the page answers the client app itself
    if (state === 'ready') {
      told.current = true;
    } else if (state === 'sign-in') {
      told.current = true;
      service.notifyReadyToUse();
    } else if (state === 'failed') {
      told.current = true;
      service.throw(new Error('Docs cannot serve this intent'));
    }
  }, [service, state]);

  return state === 'ready' && service
    ? { status: 'ready', service }
    : ({ status: state } as IntentServiceState);
};
