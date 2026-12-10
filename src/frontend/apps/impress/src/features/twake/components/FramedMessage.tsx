import { Button } from '@gouvfr-lasuite/ui-components';
import { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

import { Box, Text } from '@/components';

export const FramedMessage = ({ children }: { children: ReactNode }) => (
  <Box $align="center" $justify="center" $height="100dvh" $padding="base">
    <Text $textAlign="center" $variation="secondary">
      {children}
    </Text>
  </Box>
);

/** No login can happen in the frame of another app: Docs opens in a tab. */
export const FramedSignIn = () => {
  const { t } = useTranslation();
  return (
    <FramedMessage>
      {t('Sign in to Docs in another tab, then try again.', {
        description:
          'Message of a Docs page framed by another app when the user has no Docs session',
      })}
      <Box $margin={{ top: 'base' }}>
        <Button
          onClick={() => window.open('/', '_blank', 'noopener')}
          size="small"
        >
          {t('Open Docs', {
            description:
              'Button of the share page framed by Drive opening Docs in a new tab',
          })}
        </Button>
      </Box>
    </FramedMessage>
  );
};
