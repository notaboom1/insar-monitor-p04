# Provenance and third-party components

This package implements an independent PS processing approach. It contains
original Python and C++ implementation code, not a translated or vendored
copy of the StaMPS MATLAB or SNAPHU source. Its algorithms differ from those
programs. Source references and exact upstream pins are in
`docs/source_reference.md`.

The project's MIT license covers its own implementation. It does not replace
the licenses of Python, NumPy, SciPy, HDF5/h5py, their numerical libraries,
PyInstaller or dependencies collected into a binary distribution. The build
script collects installed distribution notices and the interpreter license
into the worker bundle. Inspect the actual bundle inventory before shipping
it inside the parent application's installer.

No StaMPS MATLAB scripts, MATLAB runtime, SNAPHU binary, or third-party SAR
dataset are included. A real input fixture was retrieved for local validation;
only aggregate test evidence, source URLs, and hashes are delivered. The
synthetic fixture generator and generated analytic example are part of this
package and can be redistributed under its MIT license.

The optional `validation/export_stamps_reference.m` is original interchange
glue. It is used only in a reference validation environment. It is never
needed by the packaged processing engine or by its end user.
