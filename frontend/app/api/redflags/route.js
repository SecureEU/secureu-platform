import { NextResponse } from 'next/server'

// Default to the local service, NOT a third party. This used to fall back to a
// university-hosted instance, so a deployment built without the variable set
// would silently proxy customer log queries off-site and render the answers as
// if they were local.
const REDFLAGS_API = process.env.NEXT_PUBLIC_REDFLAGS_API_URL || 'http://localhost:8002'

// The Red Flags API validates the dashboard's JWT, so the caller's token has to
// cross the proxy. Forwarding only Accept/Content-Type returned 401 for every
// request once authentication was enabled.
function forwardAuth(request, headers) {
  const auth = request.headers.get('authorization')
  if (auth) headers['Authorization'] = auth
  return headers
}

export async function GET(request) {
  try {
    const { searchParams } = new URL(request.url)
    const endpoint = searchParams.get('endpoint') || 'incidents'

    // Build the target URL with all query params except 'endpoint'
    const params = new URLSearchParams()
    for (const [key, value] of searchParams.entries()) {
      if (key !== 'endpoint') {
        params.append(key, value)
      }
    }

    const targetUrl = `${REDFLAGS_API}/${endpoint}${params.toString() ? '?' + params.toString() : ''}`
    console.log('Proxying to:', targetUrl)

    const response = await fetch(targetUrl, {
      method: 'GET',
      headers: forwardAuth(request, {
        'Accept': 'application/json',
        'Content-Type': 'application/json'
      })
    })

    if (!response.ok) {
      // Pass the upstream body through. Replacing it with "Backend returned N"
      // threw away FastAPI's `detail`, so a 422 explaining exactly which
      // parameter was wrong reached the user as a bare status code.
      const body = await response.text().catch(() => '')
      let parsed = null
      try { parsed = body ? JSON.parse(body) : null } catch { parsed = null }
      return NextResponse.json(
        parsed || { error: `Backend returned ${response.status}` },
        { status: response.status }
      )
    }

    const data = await response.json()
    return NextResponse.json(data)
  } catch (error) {
    console.error('Proxy error:', error)
    return NextResponse.json(
      { error: 'Failed to fetch from backend' },
      { status: 500 }
    )
  }
}
