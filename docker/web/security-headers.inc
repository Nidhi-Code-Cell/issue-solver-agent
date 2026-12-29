# Security headers for the web app. Included by every location in nginx.conf: nginx drops the
# headers of an outer block as soon as an inner one adds its own, so they must be repeated.
#
# The Content-Security-Policy names exactly what the page may load:
#   - script and style: only its own files (the build has no inline script or style)
#   - images: its own, small embedded ones, and GitHub's picture host (avatars)
#   - connections: itself and the API (the address is put in when the image is built)
#   - nothing may frame it, change its base address, or submit a form elsewhere
# __API_ORIGIN__ is replaced during the image build by the API's origin (scheme, host, port).
add_header Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://avatars.githubusercontent.com; font-src 'self'; connect-src 'self' __API_ORIGIN__; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'" always;
add_header X-Content-Type-Options "nosniff" always;
add_header X-Frame-Options "DENY" always;
add_header Referrer-Policy "no-referrer" always;
add_header Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()" always;
add_header Cross-Origin-Opener-Policy "same-origin" always;
