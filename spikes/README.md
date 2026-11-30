# M0 spikes

Throw-away experiments of milestone M0 (S1 to S8). Spike code is never copied
into the product without the review a new change gets. Each directory has a
README with question, setup, command to reproduce, result against the threshold
and whether the fallback was taken. Raw data lives under `docs/m0/raw/<spike>/`,
measurement records under `docs/m0/`.

| Spike | Directory | Question |
| --- | --- | --- |
| S1 | `s1-standing-grant/` | Does the standing grant carry (offline session, token exchange, revocation)? |
| S2 | `s2-conversation-inlet/` | Is the Flow inlet fast enough for conversations? |
| S3 | `s3-reader-planner/` | Does the reader/planner split hold with a local model, and stay useful? |
| S4 | `s4-channels/` | Do the channels deliver what the channel contract needs? |
| S5 | `s5-audience-live/` | Is the audience rule tight on a live system with concurrent joins? |
| S6 | `s6-model-fitness/` | Which local models carry which levels? |
| S7 | `s7-throughput/` | Does the volume model hold (classification throughput)? |
| S8 | `s8-chat-approval/` | Does approval in chat carry (attribution, card, one-time code)? |

All spikes run against the development stack (`make dev-up`) on the
development machine, not on reference hardware.
