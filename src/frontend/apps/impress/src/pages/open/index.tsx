import dynamic from 'next/dynamic';
import Head from 'next/head';
import { useRouter } from 'next/router';
import { ReactElement, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { Loading } from '@/components';
import {
  FramedMessage,
  FramedSignIn,
  docIdOf,
  useIntentService,
} from '@/features/twake';
import { NextPageWithLayout } from '@/types/next';

const FramedDoc = dynamic(
  () =>
    import('@/features/twake/components/FramedDoc').then((mod) => ({
      default: mod.FramedDoc,
    })),
  { ssr: false, loading: () => <Loading /> },
);

/**
 * The service of the cozy intent OPEN: another app of the Workplace (Chat)
 * frames this page with the address of a document, the page shows the
 * document alone, without the rest of Docs.
 */
const Page: NextPageWithLayout = () => {
  const { t } = useTranslation();
  const { events } = useRouter();
  const intent = useIntentService();
  const [opened, setOpened] = useState<{ id: string; url: string } | null>(
    null,
  );
  const [failed, setFailed] = useState(false);
  const started = useRef(false);

  // The editor links to other documents and opens the subpages it creates:
  // they open in a tab, the frame keeps its document. Throwing is how the
  // router of Next.js lets a listener cancel a route change.
  useEffect(() => {
    const openInTab = (url: string) => {
      window.open(
        new URL(url, window.location.origin).toString(),
        '_blank',
        'noopener',
      );
      events.emit('routeChangeError');
      throw new Error('The frame keeps its document');
    };
    events.on('routeChangeStart', openInTab);
    return () => events.off('routeChangeStart', openInTab);
  }, [events]);

  useEffect(() => {
    if (intent.status !== 'ready' || started.current) {
      return;
    }
    started.current = true;
    const { service } = intent;
    const data = service.getData() as { url?: unknown } | null;
    const id = docIdOf(data?.url, window.location.origin);
    if (!id) {
      service.throw(new Error('The intent names no document of this Docs'));
      setFailed(true);
      return;
    }
    service.notifyReadyToUse();
    setOpened({ id, url: `${window.location.origin}/docs/${id}/` });
  }, [intent]);

  if (intent.status === 'sign-in') {
    return <FramedSignIn />;
  }
  if (failed || intent.status === 'failed') {
    return (
      <FramedMessage>
        {t('This document cannot be opened from here.', {
          description:
            'Message of the open page framed by another app when the document cannot be opened',
        })}
      </FramedMessage>
    );
  }
  return (
    <>
      <Head>
        <meta name="robots" content="noindex" />
      </Head>
      {opened ? <FramedDoc id={opened.id} url={opened.url} /> : <Loading />}
    </>
  );
};

Page.getLayout = (page: ReactElement) => page;

export default Page;
