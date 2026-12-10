export function createSceneCameraIntent() {
  let userControlsView = false
  return {
    routeChanged() { userControlsView = false },
    recordUserView() { userControlsView = true },
    allowsAutomaticFit() { return !userControlsView },
  }
}

export function showSceneProfileCursor(flightActive: boolean, perspective: 'follow' | 'first-person') {
  return !flightActive || perspective === 'follow'
}
