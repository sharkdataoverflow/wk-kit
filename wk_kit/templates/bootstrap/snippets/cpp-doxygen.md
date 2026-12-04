<!-- Insert the matching section into AGENTS.md and docs/COMMENT_STYLE.md only when a C/C++ repository uses or explicitly requests Doxygen. -->

### For AGENTS.md

For C/C++ declarations using Doxygen, document public, protected, and private
declarations. Every member function—including constructors, destructors,
operators, inline functions, and `default` or `delete` functions—must use a
multiline `/** ... */` block whose first item is `@brief`. Every callable
non-`void` member function must document all meaningful results with `@return`;
deleted functions do not use `@return`. Never use a single-line Doxygen block
for a member function.

### For docs/COMMENT_STYLE.md

## C/C++ Doxygen Contract

Document every public, protected, and private declaration: types, enums and
non-obvious enumerators, constructors, destructors, methods, operators, fields,
static members, aliases, templates, free functions, and extension interfaces.

Private-declaration comments should state responsibilities concisely, covering
ownership, lifetime, threading, locking, memory ordering, state transitions,
rollback, fail-closed behavior, stale-event handling, version checks,
backpressure accounting, and overflow protection when applicable.

### File

Place the file comment before the include guard, `#pragma once`, or includes:

```cpp
/**
 * @file
 * @brief <State the file's responsibility.>
 */
```

### Namespace or Public Type

```cpp
/**
 * @brief <State the namespace or type's observable role.>
 *
 * <Describe important ownership, lifetime, threading, or invariants.>
 *
 * @tparam T <Describe the template contract and constraints.>
 * @note <Add only information callers need to use the type correctly.>
 */
template <typename T>
class Example;
```

### Member Function

Every member function uses a multiline Doxygen block whose first item is
`@brief` (including constructors, destructors, operators, inline functions, and
`default` or `delete` functions). Every callable non-`void` member function
documents all meaningful results with `@return`; deleted functions do not use
`@return`. Never use a single-line Doxygen block for a member function.

```cpp
/**
 * @brief <State the operation and its observable result.>
 *
 * <Describe suspension, scheduling, ownership, lifetime, cancellation,
 * timeout, concurrency, or error behavior when applicable.>
 *
 * @tparam T <Describe each template parameter in declaration order.>
 * @param input <Describe accepted values, units, ownership, and lifetime.>
 * @param timeout <Describe units, valid range, and sentinel behavior.>
 * @return <Describe every meaningful result, including false, empty, and errors.>
 * @throws ErrorType <Describe only an exception that can escape.>
 * @note <Add a non-obvious usage constraint.>
 * @warning <Add a concrete misuse or safety risk.>
 */
Result<T> Run(Input input, Duration timeout);
```

### Short Descriptions

Use `//!` for short fields, enumerators, constants, and aliases:

```cpp
enum class State {
  //! Work has not started.
  kIdle,
  //! Work is executing and may be cancelled.
  kRunning,
};

//! Associated executor; this object does not own it.
Executor* executor_ = nullptr;
```

Short types, enums, traits, or internal free-function helpers may use a
single-line Doxygen block (`/** @brief ... */`), but member functions never may.

### Tag Order

Use only applicable tags in this order: `@brief`, detailed paragraphs,
`@tparam`, `@param`, `@return`, `@throws`, `@note`, `@warning`. Match `@tparam`
and `@param` names and order to the declaration.
