# Security and operational restrictions

The wire ABI distinguishes the physical hardware envelope, the permitted
device capabilities, host policy and the application request. Hardware
bounds are descriptive. The permitted descriptor forms host-side
validation. Firmware MUST independently enforce all safety restrictions
regardless of the client's interpretation or privilege.

Discovering or writing a configuration never authorises TX. A send requires
an explicit TX request. Some devices also require a separate arming action.
The CLI respects advertised TX constraints and retry delays. Restrict
device access to the intended operators, and follow applicable RF rules
and the manufacturer's operating conditions.

The local serial lock coordinates cooperating clients. The frame syntax
provides no authentication or encryption. Discovery is a capability
exchange, not an identity attestation. Use an independently authenticated
transport if adding remote access and enforce operator policy there.
A vendor UUID identifies an extension and does not establish trust.

Host parsers bound frame, profile, descriptor and queue sizes. Malformed,
oversized, stale or contradictory records are rejected or counted as
framing loss. Binary data is preserved without terminal interpretation.
A lost reply can hide an already performed send. Retry only after
establishing the actual result and receiving a new explicit request.
A session failure invalidates its ownership. No generic operation
disables manufacturer's constraints.
