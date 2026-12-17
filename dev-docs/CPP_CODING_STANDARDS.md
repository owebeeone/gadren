# C++ coding standards: types with meaning

Status: written 14 November 2026. The rules marked **stated** are ones the
project owner gave as standing instructions. The rules marked **proposed**
are how I would complete them; they are not agreed.

The examples illustrate coding techniques and their limitations. They are
not implementation templates; the notes below identify the rules each
example still needs to satisfy.

Two further rules apply to all code and are stated here so that they are in
one place:

- Every control-flow body is a compound statement in braces, including
  single-statement and empty bodies of `if`, `else`, `for`, `while` and `do`.
- Conditional compilation has an explicit enclosing boundary. Rule 6 below is
  stricter for C++: no preprocessor conditionals at all.

## The rules

| # | Rule | Status |
| --- | --- | --- |
| 1 | No bare integer in an interface | Stated |
| 2 | No magic value; a state has a name | Stated |
| 3 | A traits class supplies the semantic types | Stated |
| 4 | Header-only templates | Stated |
| 5 | Every collaborator is substitutable | Stated |
| 6 | No preprocessor conditionals in user code | Stated |
| 7 | An encoding is private to the type that stores it | Proposed |
| 8 | A result is a named type, not a `bool` | Proposed |
| 9 | Each typed number has only the operations that mean something | Proposed |
| 10 | Erasing a type is done once, in a named type | Proposed |
| 11 | Structured logging is lazy but always type-checked | Stated, 17 November 2026 |
| 12 | Consistent formatting and vertical whitespace | Stated, 18 November 2026 |

## 1. No bare integer in an interface

A parameter or return value of type `std::uint64_t` or `std::size_t` says how
wide a number is and nothing about what it counts. Two such parameters can be
swapped without a compiler error. Give each quantity its own type.

The example wraps an integer with a tag type, so numbers with different tags
do not mix and none converts from a bare integer without being asked:

```cpp
template<class Tag, std::unsigned_integral Representation>
class Ordinal {
public:
    constexpr explicit Ordinal(Representation value) noexcept : value_(value) {}
    constexpr Representation value() const noexcept { return value_; }
    friend constexpr auto operator<=>(const Ordinal&, const Ordinal&) noexcept = default;
private:
    Representation value_{};
};

struct CommitNumberTag;
template<std::unsigned_integral Representation>
using BasicCommitNumber = Ordinal<CommitNumberTag, Representation>;

struct CellCountTag;
using CellCount = Ordinal<CellCountTag, std::size_t>;
```

With this, `read(commit_number)` cannot be called with a cell count, and
`CellArray::create(transaction, CellCount)` cannot be called with a commit
number.

`std::unsigned_integral` is a standard concept. It only checks that the
representation is a built-in unsigned integer. The meaning comes from the
tag, not from the concept.

**Where the example falls short.** It is a first step and should not be
copied as it is:

- The constructor and `value()` are public, so any code can still put an
  integer in or take one out.
- One template serves commit numbers, cell counts and entry counts. A commit
  number therefore has `doubled()`, which means nothing.
- Positions inside an array are still bare `std::size_t` in loops and in
  `CellArray::at`.
- Byte sizes and alignments passed to the allocator are bare `std::size_t`.

Rule 9 says what to do instead.

## 2. No magic value; a state has a name

A constant such as `active = 0` tells the reader nothing, and any integer can
be compared with it. A state is a value of a type that can only be made
through named functions and asked through named questions:

```cpp
template<class Commit>
class TransactionState {
public:
    static constexpr TransactionState active() noexcept;
    static constexpr TransactionState committed(Commit number) noexcept;
    static constexpr TransactionState retired() noexcept;

    constexpr bool is_active() const noexcept;
    constexpr bool is_committed() const noexcept;
    constexpr bool is_retired() const noexcept;
    constexpr Commit commit() const noexcept;   // only for a committed transaction
};
```

The same file does this for `Origin` (a commit, or the time before every
commit), `Marker` (empty, fresh, settled) and `SlotTarget` (an object, or an
array of versions). In each, the constructor is private, so there is no way to
make a value that is not one of the named cases.

A special case that used to be "the number zero" becomes a named case of its
own. `Origin::before_every_commit()` replaces "commit number 0 means there
was no commit".

## 3. A traits class supplies the semantic types

A component does not name a concrete integer, pointer or record type. It
takes one template parameter, the traits, and asks it for each type. The header comment of the example
lists what a traits class must supply:

```text
commit_number                 the number of a commit; a reader's version
record                        the transaction's record (its control block)
stored_pointer<U>             load() -> U*, store(U*)
stored_slot<T, Versions>      load() -> SlotTarget<T, Versions>, store(...)
stored_marker<Record>         load() -> Marker<Record, commit_number>, store(...)
stored_ordinal<O>             load() -> O, store(O)
```

The component then reads as its meaning, with no storage detail:

```cpp
template<class T, class Traits>
struct Cell {
    typename Traits::template stored_marker<typename Traits::record> marker;
    typename Traits::template stored_pointer<T> pointer;
};
```

There are two kinds of type in play, and they are kept apart:

- **A value type** says what something is: `TransactionState`, `Marker`,
  `CellCount`. It is in `semantic_types.h` and knows nothing about storage.
- **A stored type** says how a value is kept in memory: `stored_state`,
  `stored_marker`. It is in the traits class, and its interface is `load()`
  returning the value type and `store()` taking it.

**Where the example falls short.** Both traits classes write
`BasicCommitNumber<std::uint64_t>` themselves, so the width of a commit number
is fixed inside them. The representation should be a parameter of the traits
class, so a test can use a small one to reach wrap-around.

## 4. Header-only templates

Components and containers are templates in headers. There is no `.cpp` file
to link, and a test includes only what it tests. The transactional pointer's
tests are one source file.

This applies to containers too. The intended shape: the stored pointer family, the runtime pointer family, the
allocator and the transaction manager are all template parameters.

## 5. Every collaborator is substitutable

A component must be testable without the machinery around it. Anything it
calls is a template parameter or a member of the traits, never a concrete
class.

**A concept states what a collaborator must provide**:

```cpp
template<class Transaction, class Traits>
concept WriteTransactionFor =
    requires(Transaction& transaction, const Transaction& observed, void* block, std::size_t bytes) {
        { transaction.allocate_bytes(bytes, bytes) } -> std::same_as<void*>;
        transaction.retire_bytes(block, bytes);
        { observed.horizon() } -> std::same_as<typename Traits::commit_number>;
        { transaction.record() } -> std::same_as<typename Traits::record&>;
        { observed.existing_record() } -> std::same_as<typename Traits::record*>;
    };
```

The tests supply a small transaction class that meets the concept. No store,
allocator or reader table from the real system is needed.

**Two complete bindings exist from the start.** `MappedTraits` puts every
field in a mapped segment. `HeapTraits` puts every field in a `std::atomic` in
ordinary memory. The transaction record is substituted the same way:
`PagedTransactionRecord` takes pages from the allocator, and
`FixedTransactionRecord` keeps its entries inside itself.

**Every test runs against every binding.** The test class is a template over
a "world", and `main` runs it twice. A fault that only one binding has shows
up as a difference between the two runs.

The concept above still uses bare `std::size_t` for sizes, which breaks rule
1. It is quoted for the technique.

## 6. No preprocessor conditionals in user code

No `#if` or `#ifdef`. A platform difference is a separate source file, and
the build compiles one. A build-time choice is a header selected by the
include path.

For example, a platform layer has `platform_windows.cpp`
and `platform_posix.cpp` behind one `platform.h`, and `posix_linux/` and
`posix_macos/` each hold a header of the same name for the one thing those two
systems do differently.

Inside a template, a compile-time choice is `if constexpr` on a template
parameter, as `MappedTraits` does with its `checked` parameter.

## 7. An encoding is private to the type that stores it

How a value is packed into a word is known in exactly one place. The words
that mean "active" and "retired" are private constants of the stored type,
and nothing outside can name them:

```cpp
class stored_state {
public:
    using state_type = TransactionState<commit_number>;
    state_type load() const noexcept;
    void store(state_type state) noexcept;

private:
    static constexpr word active_word = 0;
    static constexpr word retired_word = 1;
    static constexpr word first_commit_word = 2;
    stored_word word_;
};
```

The numbers 0, 1 and 2 still exist, because a word has to hold something.
The rule is about where they are visible: inside one private section, with
names, behind an interface that speaks only in `TransactionState`.

The raw word type is private to the traits class as well: `word` and
`stored_word` are declared in a private section of `MappedTraits`.

## 8. A result is a named type, not a `bool`

A function that can end in more than one way returns a type that names the
ways:

```cpp
enum class Replacement {
    of_committed, // the object was committed; the caller retires it
    of_own,       // the object was written earlier in the same transaction
};

template<class Object>
struct Replaced {
    Object* object = nullptr;
    Replacement replacement = Replacement::of_committed;
};

enum class Collapse { done, already_plain, still_needed };
```

`write` returns `Replaced<T>`, and `collapse` returns `Collapse`. A caller
reads `if (result == Collapse::still_needed)`, where a `bool` would have
needed a comment to say which way was true.

## 9. Each typed number has only the operations that mean something

This is the correction to the example in rule 1. A separate type per
quantity, each with its own small set of operations:

| Type | Operations |
| --- | --- |
| A commit number | Compare, `first()`, `next()` |
| A count of cells | `two()`, `doubled()`, and iteration that yields an index |
| An index of a cell | Obtained only from a count; the only thing `at` accepts |
| A byte count, an alignment | What an allocation call takes |

The raw representation is reachable only by the stored type that packs it.
That can be done by making the stored type a friend, or by giving the traits
class the only conversion functions. No public `value()`.

Then a loop over an array is written over the count, and never produces a
bare integer:

```cpp
for (const CellIndex index : capacity) { ... array.at(index) ... }
```

None of this is in the example. It is what the review of the example
concluded was missing.

## 10. Erasing a type is done once, in a named type

Sometimes a type has to be forgotten. The example's case is a list of places
to restore, walked by code that cannot know what types were written. Do not
fall back to `void*` and an integer. Give the erased forms their own types,
with private contents that only one class can open:

```cpp
class erased_value {
public:
    constexpr erased_value() noexcept = default;
private:
    friend struct MappedTraits;
    constexpr explicit erased_value(word content) noexcept : content_(content) {}
    word content_ = 0;
};
```

The typed side produces an erased value through a named function, and the
traits class is the only code that can put one back.

## 11. Structured logging is lazy but always type-checked

Use gyldan-log for new diagnostic instrumentation. A call identifies a category,
a constant severity, a named event and alternating name/value fields. Callers
do not assemble free-form messages. Record operation, transaction, file and
phase evidence as named fields where relevant; file/line/function, producer
thread and timestamp are captured automatically.

The call-site macro inserts an ordinary constant build guard and an ordinary
runtime enablement guard before evaluating payload expressions. Keep disabled
logging type-checked: no `#if` exclusion or build-disabled `if constexpr` branch.
Both named-severity macros and the general macro require constant severity.
Runtime APIs adjust the category's enablement, not the statement's severity.
Macro temporaries use long project-specific names and avoid reserved identifiers.

Asynchronous records must own a stable snapshot before the producer returns.
Copy primitive values and borrowed contents; constness does not establish
lifetime. Retaining shared ownership requires an explicit immutability contract
through every alias. Capture and rendering are separate policies; queued owning
C++ objects receive proper construction and destruction. Logging failures must
not change transaction results, and loss/failure must remain observable.

A logged object may supply a lazy description callback. Invoke it only on the
producer at the call site after both guards pass. A bound logger retains the
owner while its callback borrows stable internal state; an owning back-reference
must not form a cycle. Queue only captured values, never a callback that later
queries the object on the delivery thread.

Keep runtime, reporters, formatters and output sinks substitutable. The logging
library has explicit handles and no global singleton. Gyldan integration binds
the destination and database/handle identity into the first logger argument;
methods may retain it in their owning context. A global configuration registry
must not become a mutable current-database selector. OS-specific sink operations
remain in gyldan-files.

See [calling examples](../gyldan-log/dev-docs/API_USAGE_SKETCH.md) and
[lifetime and delivery contract](../gyldan-log/dev-docs/DESIGN.md).

## 12. Consistent formatting and vertical whitespace

Use clang-format **19.1.5** for C++ formatting on Windows, WSL, macOS and
Raspberry Pi. The formatter version is independent of the C++ compiler version.
The workspace's [.clang-format](../.clang-format) is the canonical configuration;
[.clang-format-version](../.clang-format-version) pins the formatter version.
Every member repository containing maintained C++ sources keeps identical copies
of both files at its root, so a standalone checkout has the same formatting.
Update the canonical configuration and its member copies together.

The style uses LLVM as its base, four-space indentation and a 100-column limit.
Keep the existing brace placement. Every control-flow body still requires braces;
formatting does not replace that source rule. Preserve include and using-declaration
order, and keep string literals intact; an unbreakable literal may exceed the
column limit.

- Separate class, struct, enum and function definition blocks with one blank
  line, including adjacent member-function definitions. In particular, multiline
  functions must not run directly into the next definition.
- Keep at most one consecutive blank line. Within functions, use blank lines to
  separate meaningful groups of statements; authors choose those groups, and the
  formatter preserves their spacing within that limit.
- Keep empty functions compact, but expand nonempty functions and control-flow
  bodies instead of packing them onto one line.

The corresponding settings are:

```yaml
BasedOnStyle: LLVM
IndentWidth: 4
ColumnLimit: 100
AllowShortIfStatementsOnASingleLine: Never
AllowShortBlocksOnASingleLine: Never
AllowShortFunctionsOnASingleLine: Empty
SeparateDefinitionBlocks: Always
MaxEmptyLinesToKeep: 1
SortIncludes: Never
SortUsingDeclarations: Never
BreakStringLiterals: false
```

Configure editors to use the pinned executable and the repository configuration.
For a selected file, these commands apply the style and check it without editing:

```sh
clang-format --version
clang-format --style=file -i path/to/header.h
clang-format --style=file --dry-run --Werror path/to/header.h
```

The version output must match `.clang-format-version`. Use that same version for
formatting checks run through GCI. Do not format generated sources, vendored
dependencies, scratch probes or build output as part of a maintained-source pass.
Keep broad formatting changes in their own commits, separate from behavior fixes.

The initial preview in [key.h](../gyldan-core/include/gyldan/core/key.h) was
reviewed and approved before the maintained-source formatting pass. Generated
sources, vendored dependencies, scratch probes and build output remain excluded.
The formatting pass does not enable a new repository-wide CI gate.

## A check to apply to new code

Before a header is accepted, ask of each of these:

1. Does any public function take or return a built-in integer?
2. Does any comparison use a literal, such as `== 0`?
3. Does the component name a concrete storage type, record, allocator or
   transaction?
4. Is there a second traits class or stand-in that lets it run with no
   files?
5. Is there a `.cpp` file that a test would have to link?
6. Is there an `#if`?
7. Can code outside one class see how a value is packed into a word?
8. Does any function return `bool` where two outcomes need names?

Every "yes" to 1, 2, 3, 5, 6, 7 or 8, and a "no" to 4, is a fault to fix
before the code is built on.

## Not covered

- Rules for objects placed in mapped memory: which types are allowed, and
  whether constructors and destructors may do work. A concept excluding
  virtual functions and virtual bases was discussed and not decided.
- Naming and file layout. Formatting and vertical whitespace are covered by rule 12.
- Rust. The only Rust rule so far is that a file stays under 1,000 lines.
