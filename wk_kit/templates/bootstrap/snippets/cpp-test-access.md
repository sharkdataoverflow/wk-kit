- <!-- gate:cpp-test-access --> **MUST (C/C++):** test behavior through public
  interfaces by default; do not introduce a `friend` test peer solely to access
  private members. If private logic needs direct testing, first consider
  extracting a focused component with a testable public interface, and use
  friend-based test access only after inspection confirms no reasonable
  alternative exists.
