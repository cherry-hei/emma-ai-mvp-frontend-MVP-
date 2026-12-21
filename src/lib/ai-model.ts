export function modelName(id?: string | null) {
  switch (id) {
    case 'global.moonshotai.kimi-k3.1': return 'Kimi K3.1 Pro'
    case 'global.moonshotai.kimi-k3': return 'Kimi K3'
    default: return id || 'AI'
  }
}

export function providerLabel(provider?: string | null, modelId?: unknown) {
  if (provider !== 'bedrock') return provider
  return typeof modelId === 'string' && modelId
    ? `${modelName(modelId)} · Amazon Bedrock`
    : 'Amazon Bedrock'
}
