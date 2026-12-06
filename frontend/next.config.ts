import type { NextConfig } from 'next';

const backendUrl = (process.env.BACKEND_URL ?? 'http://127.0.0.1:8000').replace(/\/$/, '');

const nextConfig: NextConfig = {
  // The backend may stay silent while the model (and then the fallback model) is thinking;
  // the default proxy timeout of 30 seconds would cut such a request off.
  experimental: { proxyTimeout: 150_000 },
  async rewrites() {
    return [
      {
        source: '/api/:path*',
        destination: `${backendUrl}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
