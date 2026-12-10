import { APIError, errorCauses, fetchAPI } from '@/api';

interface CreateDocWithContentParams {
  title?: string;
  /** Markdown */
  content: string;
}

export const createDocWithContent = async ({
  title,
  content,
}: CreateDocWithContentParams): Promise<{ id: string }> => {
  const response = await fetchAPI('twake/documents/', {
    method: 'POST',
    body: JSON.stringify({ title, content }),
  });
  if (!response.ok) {
    throw new APIError(
      'Failed to create the document',
      await errorCauses(response),
    );
  }
  return response.json() as Promise<{ id: string }>;
};
