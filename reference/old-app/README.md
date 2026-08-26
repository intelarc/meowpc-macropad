# Vendor binaries are deliberately not included

The original "MINI KeyBoard" tool is the vendor's proprietary software and is
not redistributed here.

To reproduce the analysis, put your own copy of the vendor tool in this folder:

```
MINI KeyBoard.exe
MINI KeyBoard.pdb
HidLibrary.dll
Theraot.Core.dll
```

What *is* included is our own analysis of it, in `../decompiled/` — IL listings
of the methods that carry the protocol, written up in `../../docs/PROTOCOL.md`.
Reverse engineering was done for interoperability: to make hardware we own work
without the vendor's tool.
