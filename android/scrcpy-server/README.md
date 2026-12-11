# Mapping control server

The packaged Android server is built from [scrcpy 3.3.1][upstream] with
[mapping-control.patch](mapping-control.patch). The Helper selects the
control-only connection and uses Waydroid Helper control protocol version 1.
The shell command still uses scrcpy's upstream version argument. `READY`
carries the control protocol version, connection ID and current display state.

Run `./android/scrcpy-server/build.sh` from the repository with a JDK and
Android SDK Platform 36 and Build-Tools 36.0.0 installed. The script applies
the patch in a temporary checkout and replaces the bundled server under
`waydroid_helper/controller/third_party/`. Package the binary with its
matching Python control client.

[upstream]: https://github.com/Genymobile/scrcpy/tree/5b18ce0d2e91fd9875b3fe3b10a2c5dcb4399cd1
