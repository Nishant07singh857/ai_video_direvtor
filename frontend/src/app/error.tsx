'use client'; // Error components must be Client Components

import { useEffect } from 'react';

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    // Log the error to an error reporting service
    console.error(error);
  }, [error]);

  return (
    <main id="main-content" className="flex flex-col items-center justify-center min-h-screen bg-gray-900 text-white px-4 text-center">
      <h1 className="text-2xl font-bold mb-4">Something went wrong!</h1>
      <p role="alert" className="mb-4 text-red-300">{error.message}</p>
      <button
        onClick={
          // Attempt to recover by trying to re-render the segment
          () => reset()
        }
        className="px-4 py-2 bg-blue-600 hover:bg-blue-700 rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-300 focus-visible:ring-offset-2 focus-visible:ring-offset-gray-900"
      >
        Try again
      </button>
    </main>
  );
}
