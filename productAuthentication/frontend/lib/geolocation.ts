export interface DeviceCoordinates {
  lat: number
  lon: number
}

export function getDeviceCoordinates(): Promise<DeviceCoordinates> {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) {
      reject(new Error("This browser does not support device location."))
      return
    }

    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        resolve({ lat: coords.latitude, lon: coords.longitude })
      },
      (error) => {
        if (error.code === error.PERMISSION_DENIED) {
          reject(new Error("Allow location access in your browser to verify a product."))
        } else if (error.code === error.TIMEOUT) {
          reject(new Error("Could not determine your location in time. Please try again."))
        } else {
          reject(new Error("Could not determine your location. Check your device location settings."))
        }
      },
      { enableHighAccuracy: false, maximumAge: 60_000, timeout: 10_000 },
    )
  })
}

export async function getDeviceLocation(): Promise<string> {
  const { lat, lon } = await getDeviceCoordinates()
  return `${lat.toFixed(4)}, ${lon.toFixed(4)}`
}
