import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const backend = 'http://localhost:8000';
const paths = [
  'health', 'sensor-data', 'simulate', 'current-status', 'infrastructure-zones',
  'risk-score', 'anomalies', 'prediction', 'inspection', 'verification',
  'readings', 'metrics', 'experiments', 'inspections', 'verifications',
];

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: Object.fromEntries(paths.map((p) => [`/${p}`, backend])),
  },
});
