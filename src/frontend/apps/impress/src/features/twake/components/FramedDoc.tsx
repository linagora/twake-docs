import { Button, TreeProvider } from '@gouvfr-lasuite/ui-components';
import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';

import { Box, Loading, Text } from '@/components';
import {
  DocCoreEditor,
  DocEditorContainer,
} from '@/docs/doc-editor/components/DocEditor';
import { useCollaboration } from '@/docs/doc-editor/hook/useCollaboration';
import {
  Doc,
  KEY_DOC,
  useDoc,
  useDocStore,
  useTrans,
} from '@/docs/doc-management';
import { ButtonAccessRequest } from '@/docs/doc-share';
import { getDocChildren, subPageToTree } from '@/features/docs/doc-tree/';

import { FramedMessage } from './FramedMessage';

interface FramedDocProps {
  id: string;
  /** The address of the document, opened in a tab */
  url: string;
}

/**
 * A document in the frame of another app: its title and its editor, nothing
 * that leads to another page of Docs, which refuses any frame.
 */
export const FramedDoc = ({ id, url }: FramedDocProps) => {
  const { t } = useTranslation();
  const {
    data: doc,
    isError,
    error,
  } = useDoc({ id }, { queryKey: [KEY_DOC, { id }], retry: false });
  const { setCurrentDoc } = useDocStore();

  useEffect(() => {
    setCurrentDoc(doc);
    return () => setCurrentDoc(undefined);
  }, [doc, setCurrentDoc]);

  if (isError && error?.status === 403) {
    return (
      <FramedMessage>
        {t('Insufficient access rights to view the document.', {
          description:
            'Message of the access denied page when the user may not open a document',
        })}
        <Box $margin={{ top: 'base' }} $align="center">
          <ButtonAccessRequest docId={id} size="small" />
        </Box>
      </FramedMessage>
    );
  }
  if (isError) {
    return (
      <FramedMessage>
        {t('This document cannot be opened from here.', {
          description:
            'Message of the open page framed by another app when the document cannot be opened',
        })}
      </FramedMessage>
    );
  }
  if (!doc) {
    return <Loading />;
  }
  return (
    <TreeProvider
      initialNodeId={doc.id}
      onLoadChildren={async (docId: string, page: number) => {
        const children = await getDocChildren({ docId, page });
        return {
          children: subPageToTree(children.results),
          pagination: {
            currentPage: page,
            hasMore: !!children.next,
            totalCount: children.count,
          },
        };
      }}
    >
      <FramedEditor doc={doc} url={url} />
    </TreeProvider>
  );
};

const FramedEditor = ({ doc, url }: { doc: Doc; url: string }) => {
  const { t } = useTranslation();
  const { untitledDocument } = useTrans();
  const isDeletedDoc = !!doc.deleted_at;
  const readOnly = !doc.abilities.partial_update || isDeletedDoc;
  useCollaboration(doc.id, readOnly);

  return (
    <Box $height="100dvh" $overflow="auto">
      <DocEditorContainer
        isDeletedDoc={isDeletedDoc}
        readOnly={readOnly}
        docHeader={
          <Box
            $direction="row"
            $align="center"
            $justify="space-between"
            $gap="base"
            // The app that frames the document draws its close button there
            $padding={{ vertical: 'base', right: 'xl' }}
          >
            <Text as="h1" $size="h3" $margin="0">
              {doc.title || untitledDocument}
            </Text>
            <Button
              size="small"
              variant="secondary"
              onClick={() => window.open(url, '_blank', 'noopener')}
            >
              {t('Open in a new tab', {
                description:
                  'Button of a document framed by another app opening it in Docs',
              })}
            </Button>
          </Box>
        }
      >
        <DocCoreEditor doc={doc} readOnly={readOnly} />
      </DocEditorContainer>
    </Box>
  );
};
