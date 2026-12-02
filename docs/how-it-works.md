# How it works

What happens to an item from the moment you save it to the moment you find it again.

## From save to answer

```mermaid
flowchart LR
  subgraph IN[Capture]
    S((Save)) --> A[CLI / folder / HTTP / Telegram export]
    A --> Q[(Inbox queue)]
  end
  subgraph WK[Worker]
    Q --> D{Type?}
    D -->|web, PDF, office| E1[Extract text]
    D -->|image| E2[OCR]
    D -->|video, audio| G{Captions?}
    G -->|yes| E3[Use captions]
    G -->|no| T{Transcriber?}
    T -->|yes| E4[Transcribe]
    T -->|no| C[/Needs clarification/]
    E1 & E2 & E3 & E4 --> K[Chunk]
    K --> N[Build note]
  end
  subgraph ST[Store]
    N --> DB[(SQLite + FTS5)]
    N --> B[(Original blobs)]
    DB --> V[Markdown vault]
  end
  subgraph US[Use]
    DB --> R[Search / Ask with citations]
    R --> O((Answer))
  end
```

## Building a note

A small local model only finds the facts. Code checks and writes the note.

```mermaid
flowchart LR
  subgraph PREP[Code]
    P1[Fix mishearings from the description] --> P2[Dictated symbols and number words to code and digits]
  end
  subgraph MODEL[Model]
    M1[Extract typed units: step, fact, claim, resource, warning]
  end
  subgraph CHECK[Code]
    V1{Number or words not in source?}
    V1 -->|yes| X((Drop unit))
    V1 -->|no| V2{Commentary or promo?}
    V2 -->|yes| X
    V2 -->|no| V3[Keep, link to source segment]
    V3 --> V4{Your reason matched?}
    V4 -->|no| M2[Focused second pass]
    V4 -->|yes| W[Compose note + mention index]
    M2 --> W
  end
  P2 --> M1 --> V1
  W --> DONE((Note))
```

- Your reason for saving is used only if you wrote it. It is never guessed.
- A fact the source does not support is dropped. Incomplete beats wrong.
- On 14 synthetic cases with `gemma4:e4b`: recall 0.99, no blocking failures
  (benchmark: [`eval/notes`](../eval/notes)).

## What a note looks like

Steps, facts and warnings are kept apart, and each one links back to the passage it came from.

![A saved note: why it was saved, a reminder, then steps, facts, warnings and resources, each with a link to its source passage](assets/reader.png)

The screenshots in this repository come from `pnpm screenshots` in `frontend/`, which seeds a throwaway home.
