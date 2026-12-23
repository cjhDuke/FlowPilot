export function createMainAgentCache({maxDetails = 24} = {}) {
  let agents = null
  let listVersion = 0
  let listRequestId = 0
  const details = new Map()
  const detailVersions = new Map()
  const detailRequestIds = new Map()

  const versionOf = (versions, id) => versions.get(id) || 0

  function pruneDetails() {
    while (details.size > maxDetails) {
      details.delete(details.keys().next().value)
    }
  }

  function getAgents() {
    return agents
  }

  function beginListRequest() {
    return {requestId: ++listRequestId, version: listVersion}
  }

  function acceptList(token, items) {
    if (!token || token.requestId !== listRequestId || token.version !== listVersion) return false
    agents = Array.isArray(items) ? items.slice() : []
    return true
  }

  function isListRequestCurrent(token) {
    return Boolean(token && token.requestId === listRequestId && token.version === listVersion)
  }

  function updateAgent(agentId, patch) {
    if (!agentId || !patch) return agents
    listVersion += 1
    listRequestId += 1
    if (agents) {
      agents = agents.map(agent => agent.id === agentId ? {...agent, ...patch} : agent)
    }

    detailVersions.set(agentId, versionOf(detailVersions, agentId) + 1)
    detailRequestIds.set(agentId, (detailRequestIds.get(agentId) || 0) + 1)
    if (details.has(agentId)) {
      details.set(agentId, {...details.get(agentId), ...patch})
    }
    return agents
  }

  function removeAgent(agentId) {
    updateAgent(agentId, {})
    if (agents) agents = agents.filter(agent => agent.id !== agentId)
    details.delete(agentId)
    return agents
  }

  function getDetail(agentId) {
    if (!agentId || !details.has(agentId)) return null
    const detail = details.get(agentId)
    details.delete(agentId)
    details.set(agentId, detail)
    return detail
  }

  function beginDetailRequest(agentId) {
    const requestId = (detailRequestIds.get(agentId) || 0) + 1
    detailRequestIds.set(agentId, requestId)
    return {agentId, requestId, version: versionOf(detailVersions, agentId)}
  }

  function acceptDetail(token, detail) {
    if (!token || !token.agentId || token.requestId !== detailRequestIds.get(token.agentId)) return false
    if (token.version !== versionOf(detailVersions, token.agentId)) return false
    details.set(token.agentId, detail)
    pruneDetails()
    return true
  }

  function isDetailRequestCurrent(token) {
    if (!token || !token.agentId || token.requestId !== detailRequestIds.get(token.agentId)) return false
    return token.version === versionOf(detailVersions, token.agentId)
  }

  return {
    getAgents,
    beginListRequest,
    acceptList,
    isListRequestCurrent,
    updateAgent,
    removeAgent,
    getDetail,
    beginDetailRequest,
    acceptDetail,
    isDetailRequestCurrent,
  }
}
