# Version and compatibility policy

- **Wire ABI:** A one-byte HELLO selects a legacy view. ABI 1.2 uses an
  [explicit minor handshake](radioctl-abi-1.2.md#negotiation) after
  discovery of a supported upgrade or a required minor. The host accepts
  only an understood view and its mandatory requirements.
- **Firmware:** The two firmware octets are vendor release information.
  They describe a build and cannot determine supported operations or
  parameter constraints.
- **Application API:** The public Python package exports
  `radioctl.API_VERSION`. It describes Python calls and types, independent
  of the wire dialect. Portable JSON configuration profiles and descriptor
  declaration files have their own schema version.

The minimum 1.1 device implements discovery, status, configuration,
cancellation and receive or acquisition. A device advertises optional
operations through tag 3 and optional vendor extensions through tag 13.
A caller selects an extension only after discovering it. Absence means
unavailable. Unknown optional records can be skipped even when other
capabilities are used. A 1.1 host MUST reject an unknown mandatory record
or required feature. Known mandatory feature IDs are 1 parameter schema,
2 configuration readback and 3 shared-resource declarations. They require
corresponding annotation/default, operation, or resource group records.

A 1.0 host predates mandatory feature processing. A device MUST enforce
safe behavior at its operation boundary. A 1.2 device with no safe
legacy view rejects the one-byte HELLO. A dual-mode device applies the
legacy schema and restrictions while that view is selected. Discovery
does not authenticate the device or the client.

ABI 1.x is experimental. Once an ID ships, minor revisions preserve
its interpretation and can deprecate it in documentation. Removing an
assigned standard field, changing a required operation's semantics or
reinterpreting units needs a new major. Implementation reports and
golden vectors are maintained separately from proposals. Independent
hardware integration and physical checks are required before making a
stable ABI designation.

The extension approach uses a bounded, length-delimited baseline and
makes mandatory extensions distinguishable from optional ones. This
follows general protocol-extension guidance without importing an
external runtime protocol or dependency. [RFC 6709](https://www.rfc-editor.org/info/rfc6709/)
