# Mapping control server

The packaged Android server is built from [scrcpy 5.2][upstream] with
[mapping-control.patch](mapping-control.patch). The Helper selects the
control-only connection and uses Waydroid Helper control protocol version 1.
The shell command still uses scrcpy's upstream version argument. `READY`
carries the control protocol version, connection ID and current display state.

Run `./android/scrcpy-server/build.sh` from the repository with a JDK and
Android SDK Platform 37.0 and Build-Tools 37.0.0 installed. The script applies
the patch in a temporary checkout and replaces the bundled server under
`waydroid_helper/controller/third_party/`. Package the binary with its
matching Python control client.

[upstream]: https://github.com/Genymobile/scrcpy/tree/ac19d5fc07d4fa6c14afd90c9f882952f7a5b59b
