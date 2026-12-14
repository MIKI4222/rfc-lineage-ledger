# RFC Lineage Ledger

**Category**  Intelligent Contracts

RFC Lineage Ledger gives dependency inventories and protocol migration reviews a verifiable graph of RFC replacements. Each GenLayer validator fetches the RFC Editor and IETF Datatracker independently and compares the exact normalized replacement and amendment edges with the leader. An observation requires agreement between both indexes and stores a revision and timestamp.

The read-only migration planner traces multiple replacements, preserves forks, reports terminal candidates, and flags missing, stale or cyclic evidence. The tests demonstrate a chain from RFC 4627 to RFC 8259 and the real split from RFC 7230 to RFCs 9110 and 9112. They also show that a validator rejects a well-formed proposal that drops a replacement or treats an amendment as a replacement.

Verified on GenLayer Studio Dev (chain ID `61997`). The deployer signed the finalized RFC 9112 observation, completing the live split test. [Deployed contract](https://explorer-studio-next.genlayer.com/address/0x48723946846bbBbD06Cd0d174BdcC4ea2f4c70F4) · [Successful RFC 9112 observation](https://explorer-studio-next.genlayer.com/tx/0xba3f5994457eba1ca98dc8e47eefa702be0db0ea49f750300a4f0e04a2825f3a)
