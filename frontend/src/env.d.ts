/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_MOCK?: string;
  /** "1" in the demo build, which runs without a server on made-up data. */
  readonly VITE_DEMO?: string;
}
