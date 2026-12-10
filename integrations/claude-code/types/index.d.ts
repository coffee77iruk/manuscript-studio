export type StudioStatus = string

declare module 'claude-code' {
  interface PluginState {
    'manuscript-studio': { status: StudioStatus }
  }
}
