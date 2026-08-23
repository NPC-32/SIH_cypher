# Two-Phone Wi-Fi Camera Setup

This prototype uses WebRTC for encrypted peer-to-peer video and FastAPI
WebSockets for signaling only. Each temporary phone link is assigned to one
room and one view (`front` or `back`) and expires after 30 minutes.

## 1. Prepare the hotspot

1. Keep the personal phone connected to the laptop for Internet access.
2. In Windows, open **Settings > Network & internet > Mobile hotspot**.
3. Share the laptop connection over Wi-Fi and turn the hotspot on.
4. Connect the two camera phones to that laptop hotspot.
5. The common Windows hotspot address is `192.168.137.1`. If Windows shows a
   different gateway on the phones, use that address in the commands below.

## 2. Create local HTTPS certificates

Open PowerShell as Administrator in the project folder:

```powershell
.\setup_hotspot_https.ps1 -HotspotIp 192.168.137.1 -InstallLaptopTrust -OpenFirewall
```

This creates a local certificate for `localhost`, `127.0.0.1`, and the hotspot
IP. It also creates `certs\hotspot-camera-ca.cer` for the camera phones.

Install that `.cer` file as a trusted CA certificate on both camera phones.
The exact menu differs by Android/iOS version. Only install the certificate on
phones dedicated to this trusted local prototype, and remove it after judging.

## 3. Start the secure server

Stop any existing HTTP server, then run:

```powershell
.\start_hotspot_server.ps1 -HotspotIp 192.168.137.1
```

Open `https://192.168.137.1:8000/admin/login` on the laptop and sign in as the
administrator. Go to **Class Cameras**, open a room, and click **Create Both
Phone Links**.

## 4. Connect the phones

1. Copy the Front View link to phone 1.
2. Copy the Back View link to phone 2.
3. Open each link in the phone browser.
4. Select the rear or front camera.
5. Press **Start Broadcast** and approve camera permission.
6. The corresponding video appears only on the authenticated admin room page.

## 5. Start the classroom matrix

1. Confirm both phone feeds are live.
2. Set the **IN movement** direction under each view so it matches the physical
   camera angle.
3. Click **Start Matrix Tracking**.
4. The admin page samples each feed every three seconds, overlays a 4 x 6 grid,
   and uses GPU InsightFace to label only consented, enrolled students.
5. A student must stabilize on both sides of the center gate before an `IN` or
   `OUT` event is stored. Use **Reset Live Tracks** after moving a camera.

Matrix events are stored in `smart_attendance.classroom_movement_events`, while
the latest per-student room state is upserted into
`smart_attendance.classroom_presence`. Raw classroom frames are not stored.

## Prototype limits

- Links and signaling state are stored in server memory and reset when the
  server restarts.
- This LAN version uses direct WebRTC connections without a TURN server.
- It is intended for one laptop hotspot and nearby phones.
- Classroom recognition is sampled rather than performed on every video frame,
  which keeps this prototype responsive on one laptop GPU.
- Continuous classroom sampling does not make a liveness claim. Door-entry
  liveness remains the responsibility of the entrance scanner.
