/** @type {import('next').NextConfig} */
// Production contract: the frontend calls relative `/api/v1/...` when
// NEXT_PUBLIC_API_URL is unset, so Next must rewrite that prefix to the
// backend. Set BACKEND_API_URL (server-only) in production, e.g.
// BACKEND_API_URL=http://backend:8000/api/v1. NEXT_PUBLIC_API_URL, when
// set, is used directly by the browser instead (see lib/api.ts).
const backendApi =
  process.env.BACKEND_API_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  'http://localhost:8000/api/v1';
const nextConfig = {
  reactStrictMode: true,
  async rewrites() {
    return [
      {
        source: '/api/v1/:path*',
        destination: `${backendApi.replace(/\/$/, '')}/:path*`,
      },
      {
        source: '/api/backend/:path*',
        destination: `${backendApi.replace(/\/$/, '')}/:path*`,
      },
    ];
  },
};

module.exports = nextConfig;
