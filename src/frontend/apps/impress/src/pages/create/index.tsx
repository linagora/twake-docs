import Head from 'next/head';
import { ReactElement, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { Loading } from '@/components';
import {
  FramedMessage,
  FramedSignIn,
  createDocWithContent,
  useIntentService,
} from '@/features/twake';
import { NextPageWithLayout } from '@/types/next';

/**
 * The service of the cozy intent CREATE: another app of the Workplace (Chat)
 * frames this page with a title and a markdown content, the page creates the
 * document and gives back its id and address.
 */
const Page: NextPageWithLayout = () => {
  const { t } = useTranslation();
  const intent = useIntentService();
  const [failed, setFailed] = useState(false);
  const created = useRef(false);

  useEffect(() => {
    if (intent.status !== 'ready' || created.current) {
      return;
    }
    created.current = true;
    const { service } = intent;
    service.notifyReadyToUse();
    const data = service.getData() as {
      title?: unknown;
      content?: unknown;
    } | null;
    if (typeof data?.content !== 'string') {
      service.throw(new Error('The intent carries no content'));
      setFailed(true);
      return;
    }
    createDocWithContent({
      title: typeof data.title === 'string' ? data.title : undefined,
      content: data.content,
    })
      .then(({ id }) =>
        service.terminate({ id, url: `${window.location.origin}/docs/${id}/` }),
      )
      .catch((error: Error) => {
        service.throw(error);
        setFailed(true);
      });
  }, [intent]);

  if (intent.status === 'sign-in') {
    return <FramedSignIn />;
  }
  if (failed || intent.status === 'failed') {
    return (
      <FramedMessage>
        {t('This document cannot be created from here.', {
          description:
            'Message of the create page framed by another app when the document cannot be created',
        })}
      </FramedMessage>
    );
  }
  return (
    <>
      <Head>
        <meta name="robots" content="noindex" />
      </Head>
      <Loading />
    </>
  );
};

Page.getLayout = (page: ReactElement) => page;

export default Page;
