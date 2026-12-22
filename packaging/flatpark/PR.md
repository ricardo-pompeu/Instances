## What

Instances (`io.github.ricardo_pompeu.Instances`) is a GNOME client for an
Ollama service on the same computer.

## Packaging and sandbox

The GNOME 51 package installs the upstream x86_64 release via extra-data.
It shares the network to reach the loopback Ollama API and permits PulseAudio
for local dictation. Wayland, fallback X11, IPC and DRI support GTK.
Document selection uses the file chooser portal. The app offers a link to the
official Ollama installation instructions when disconnected.

## Before opening this PR

- Record the public release URL, upstream screenshot source and any prior requests.
- Run FlatPark descriptor audits, the apply-extra check and install verification.
- Report exactly what worked in the installed registry build, including chat,
  PDF, restart, and any microphone or desktop features you could not test.
- If submitting as the developer, state this publicly for upstream approval.
