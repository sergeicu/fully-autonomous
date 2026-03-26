"""
GitHub REST API client for the orchestrator daemon.

Uses the `requests` library (no `gh` CLI dependency). Handles rate limiting,
pagination, retry with exponential backoff, and typed exceptions.
"""

import logging
import time
from typing import List, Optional
from urllib.parse import quote

import requests

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Typed exceptions
# ---------------------------------------------------------------------------

class GitHubAPIError(Exception):
    """Base exception for GitHub API errors."""

    def __init__(self, message: str, status_code: int = None, response: dict = None):
        super().__init__(message)
        self.status_code = status_code
        self.response = response


class AuthenticationError(GitHubAPIError):
    """Raised for HTTP 401 / 403 responses."""


class RateLimitError(GitHubAPIError):
    """Raised when the GitHub API rate limit is exceeded (HTTP 429 or 403 with
    X-RateLimit-Remaining: 0)."""

    def __init__(self, message: str, retry_after: int = 60, **kwargs):
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class NotFoundError(GitHubAPIError):
    """Raised for HTTP 404 responses."""


class ValidationError(GitHubAPIError):
    """Raised for HTTP 422 Unprocessable Entity responses."""


# ---------------------------------------------------------------------------
# Main client
# ---------------------------------------------------------------------------

class GitHubAPI:
    """GitHub REST API client for the orchestrator.

    Parameters
    ----------
    owner:
        GitHub repository owner (user or organisation name).
    repo:
        GitHub repository name.
    token:
        Personal access token or installation token with repo scope.
    api_base:
        Override the GitHub API base URL (useful for GitHub Enterprise or tests).
    """

    def __init__(
        self,
        owner: str,
        repo: str,
        token: str,
        api_base: str = "https://api.github.com",
    ):
        self.owner = owner
        self.repo = repo
        self.base_url = f"{api_base}/repos/{owner}/{repo}"
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"token {token}",
                "Accept": "application/vnd.github.v3+json",
                "User-Agent": "orchestrator-agent/1.0",
            }
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _log_rate_limit(self, response: requests.Response) -> None:
        """Log X-RateLimit-* headers from a GitHub response at DEBUG level."""
        remaining = response.headers.get("X-RateLimit-Remaining")
        reset_ts = response.headers.get("X-RateLimit-Reset")
        if remaining is not None or reset_ts is not None:
            logger.debug(
                "GitHub rate limit: remaining=%s, reset=%s",
                remaining,
                reset_ts,
            )

    def _raise_for_status(self, response: requests.Response) -> None:
        """Inspect an error response and raise the appropriate typed exception."""
        status = response.status_code
        try:
            body = response.json()
        except Exception:
            body = {"message": response.text}

        message = body.get("message", response.text)

        if status in (401, 403):
            # 403 can also be a secondary rate-limit hit
            remaining = response.headers.get("X-RateLimit-Remaining", "?")
            if status == 403 and remaining == "0":
                reset_ts = int(response.headers.get("X-RateLimit-Reset", time.time() + 60))
                retry_after = max(0, reset_ts - int(time.time())) + 1
                raise RateLimitError(
                    f"GitHub rate limit exceeded: {message}",
                    retry_after=retry_after,
                    status_code=status,
                    response=body,
                )
            raise AuthenticationError(
                f"GitHub authentication failed ({status}): {message}",
                status_code=status,
                response=body,
            )

        if status == 404:
            raise NotFoundError(
                f"GitHub resource not found: {message}",
                status_code=status,
                response=body,
            )

        if status == 422:
            # Include full errors array for 422s — GitHub buries the real reason there
            errors = body.get("errors", [])
            if errors:
                error_msgs = "; ".join(e.get("message", str(e)) for e in errors)
                full_message = f"GitHub validation error: {message} — {error_msgs}"
            else:
                full_message = f"GitHub validation error: {message}"
            raise ValidationError(
                full_message,
                status_code=status,
                response=body,
            )

        if status == 429:
            retry_after = int(response.headers.get("Retry-After", 60))
            raise RateLimitError(
                f"GitHub rate limit (429): {message}",
                retry_after=retry_after,
                status_code=status,
                response=body,
            )

        raise GitHubAPIError(
            f"GitHub API error ({status}): {message}",
            status_code=status,
            response=body,
        )

    def _request(
        self,
        method: str,
        url: str,
        max_retries: int = 3,
        **kwargs,
    ) -> requests.Response:
        """Make an API request with retry logic for rate limits and server errors.

        Retries on:
        - HTTP 429 (Too Many Requests) — honours ``Retry-After`` header.
        - HTTP 5xx server errors — exponential backoff (1 s, 2 s, 4 s, …).

        Raises typed exceptions for all non-2xx responses that are not retried.

        Parameters
        ----------
        method:
            HTTP method string (``"GET"``, ``"POST"``, etc.).
        url:
            Full URL to request.
        max_retries:
            Maximum number of retry attempts after the first failure.
        **kwargs:
            Forwarded directly to ``requests.Session.request``.
        """
        attempt = 0
        last_exc: Exception = None

        while attempt <= max_retries:
            try:
                logger.debug("GitHub API %s %s (attempt %d)", method, url, attempt + 1)
                response = self.session.request(method, url, **kwargs)
                self._log_rate_limit(response)
                logger.debug(
                    "GitHub API %s %s -> %d", method, url, response.status_code
                )

                if response.ok:
                    return response

                # --- Decide whether to retry ---
                status = response.status_code

                # Rate limited
                if status == 429:
                    retry_after = int(response.headers.get("Retry-After", 60))
                    if attempt < max_retries:
                        logger.warning(
                            "Rate limited (429) on %s %s. Sleeping %ds before retry.",
                            method,
                            url,
                            retry_after,
                        )
                        time.sleep(retry_after)
                        attempt += 1
                        continue
                    # Exhausted retries — raise typed exception
                    self._raise_for_status(response)

                # Server error — exponential backoff
                if 500 <= status < 600:
                    backoff = 2 ** attempt  # 1 s, 2 s, 4 s
                    if attempt < max_retries:
                        logger.warning(
                            "Server error (%d) on %s %s. Sleeping %ds before retry.",
                            status,
                            method,
                            url,
                            backoff,
                        )
                        time.sleep(backoff)
                        attempt += 1
                        continue
                    self._raise_for_status(response)

                # All other non-2xx — raise immediately (no retry)
                self._raise_for_status(response)

            except (AuthenticationError, NotFoundError, ValidationError, GitHubAPIError):
                # These are definitive errors; re-raise without retry.
                raise
            except RateLimitError as exc:
                if attempt < max_retries:
                    logger.warning(
                        "Rate limit error on %s %s. Sleeping %ds before retry.",
                        method,
                        url,
                        exc.retry_after,
                    )
                    time.sleep(exc.retry_after)
                    attempt += 1
                    last_exc = exc
                    continue
                raise
            except requests.RequestException as exc:
                # Network-level errors — retry with backoff
                backoff = 2 ** attempt
                if attempt < max_retries:
                    logger.warning(
                        "Network error on %s %s: %s. Sleeping %ds before retry.",
                        method,
                        url,
                        exc,
                        backoff,
                    )
                    time.sleep(backoff)
                    attempt += 1
                    last_exc = exc
                    continue
                raise GitHubAPIError(
                    f"Network error after {max_retries} retries: {exc}"
                ) from exc

        # Should not reach here, but guard defensively
        if last_exc:
            raise last_exc
        raise GitHubAPIError(f"Exhausted retries for {method} {url}")

    # ------------------------------------------------------------------
    # Public API methods
    # ------------------------------------------------------------------

    def get_issues_by_label(self, label: str, state: str = "open") -> List[dict]:
        """Fetch all issues with a given label, handling pagination.

        Uses ``per_page=100`` to minimise round-trips and follows ``Link: <...>;
        rel="next"`` headers until all pages have been consumed.

        Parameters
        ----------
        label:
            Label name to filter by (e.g. ``"agent::ready"``).
        state:
            Issue state filter — ``"open"``, ``"closed"``, or ``"all"``.

        Returns
        -------
        list of dict
            Each dict is the raw GitHub issue object (number, title, body,
            labels, state, html_url, …).
        """
        url = f"{self.base_url}/issues"
        params = {
            "labels": label,
            "state": state,
            "per_page": 100,
        }
        issues: List[dict] = []

        while url:
            response = self._request("GET", url, params=params)
            page_issues = response.json()
            issues.extend(page_issues)
            logger.debug(
                "Fetched %d issues (total so far: %d)", len(page_issues), len(issues)
            )

            # Follow pagination via Link header
            url = self._next_page_url(response)
            # params are embedded in the next-page URL already
            params = {}

        return issues

    def get_issue(self, issue_number: int) -> dict:
        """Fetch a single issue by number.

        Parameters
        ----------
        issue_number:
            The GitHub issue number.

        Returns
        -------
        dict
            Raw GitHub issue object.
        """
        url = f"{self.base_url}/issues/{issue_number}"
        response = self._request("GET", url)
        return response.json()

    def update_labels(
        self,
        issue_number: int,
        add: List[str] = None,
        remove: List[str] = None,
    ) -> None:
        """Add and/or remove labels on an issue.

        Adding uses ``POST /issues/{number}/labels``.
        Removing uses ``DELETE /issues/{number}/labels/{encoded_name}`` for each
        label individually. A 404 on deletion (label not present) is silently
        ignored.

        Parameters
        ----------
        issue_number:
            The GitHub issue number.
        add:
            Label names to add. ``None`` or empty list means no additions.
        remove:
            Label names to remove. ``None`` or empty list means no removals.
        """
        add = add or []
        remove = remove or []

        if add:
            url = f"{self.base_url}/issues/{issue_number}/labels"
            logger.debug("Adding labels %s to issue #%d", add, issue_number)
            self._request("POST", url, json={"labels": add})

        for label_name in remove:
            # Label names must be URL-encoded; "::" -> "%3A%3A"
            encoded = quote(label_name, safe="")
            url = f"{self.base_url}/issues/{issue_number}/labels/{encoded}"
            logger.debug(
                "Removing label %r from issue #%d", label_name, issue_number
            )
            try:
                self._request("DELETE", url)
            except NotFoundError:
                # Label was not on the issue — that is fine.
                logger.debug(
                    "Label %r was not present on issue #%d (404 ignored).",
                    label_name,
                    issue_number,
                )

    def get_pull_request_by_branch(self, head: str) -> Optional[dict]:
        """Find an open PR for a given head branch.

        Parameters
        ----------
        head:
            The source branch name to search for.

        Returns
        -------
        dict or None
            The PR object if found, None otherwise.
        """
        url = f"{self.base_url}/pulls"
        params = {"state": "open", "head": f"{self.owner}:{head}"}
        logger.debug("Looking for existing PR: head=%r", head)
        try:
            response = self._request("GET", url, params=params)
        except NotFoundError:
            return None
        prs = response.json()
        for pr in prs:
            if pr.get("head", {}).get("ref") == head:
                logger.info("Found existing PR #%s for head=%r", pr.get("number"), head)
                return pr
        return None

    def create_pull_request(
        self,
        title: str,
        body: str,
        head: str,
        base: str = "main",
    ) -> dict:
        """Open a new pull request.

        Parameters
        ----------
        title:
            PR title string.
        body:
            PR description / body markdown.
        head:
            The branch name that contains the changes (source branch).
        base:
            The branch the PR should merge into (default ``"main"``).

        Returns
        -------
        dict
            Raw GitHub pull request object (includes ``number``, ``html_url``, …).
        """
        url = f"{self.base_url}/pulls"
        payload = {
            "title": title,
            "body": body,
            "head": head,
            "base": base,
        }
        logger.debug(
            "Creating PR: head=%r -> base=%r title=%r", head, base, title
        )

        # Check for existing PR first — avoids 422 if one already exists
        existing = self.get_pull_request_by_branch(head)
        if existing:
            logger.info("Returning existing PR #%s for head=%r", existing.get("number"), head)
            return existing

        try:
            response = self._request("POST", url, json=payload)
        except ValidationError as e:
            # Check if it's the "PR already exists" flavour of 422
            errors = e.response.get("errors", []) if e.response else []
            for err in errors:
                if err.get("code") == "custom" and "already exists" in err.get("message", "").lower():
                    existing = self.get_pull_request_by_branch(head)
                    if existing:
                        logger.info("PR already exists (#%s), returning it", existing.get("number"))
                        return existing
            raise  # Re-raise if it's a different 422

        pr = response.json()
        logger.info("Created PR #%d: %s", pr.get("number"), pr.get("html_url"))
        return pr

    def add_issue_comment(self, issue_number: int, body: str) -> dict:
        """Post a comment on an issue.

        Parameters
        ----------
        issue_number:
            The GitHub issue number.
        body:
            Comment body (Markdown supported).

        Returns
        -------
        dict
            Raw GitHub comment object.
        """
        url = f"{self.base_url}/issues/{issue_number}/comments"
        logger.debug("Adding comment to issue #%d", issue_number)
        response = self._request("POST", url, json={"body": body})
        return response.json()

    def create_label(
        self,
        name: str,
        color: str,
        description: str = "",
    ) -> dict:
        """Create a repository label.

        If the label already exists (422 Validation Error with ``"already_exists"``
        in the error codes), the existing label is returned by fetching it.

        Parameters
        ----------
        name:
            Label name (e.g. ``"agent::ready"``).
        color:
            Six-character hex colour without leading ``#`` (e.g. ``"0075ca"``).
        description:
            Optional human-readable description.

        Returns
        -------
        dict
            Raw GitHub label object.
        """
        url = f"{self.base_url}/labels"
        payload = {
            "name": name,
            "color": color,
            "description": description,
        }
        logger.debug("Creating label %r (color=#%s)", name, color)
        try:
            response = self._request("POST", url, json=payload)
            label = response.json()
            logger.info("Created label %r", name)
            return label
        except ValidationError as exc:
            # GitHub returns 422 with code "already_exists" when the label exists.
            errors = (exc.response or {}).get("errors", [])
            if any(e.get("code") == "already_exists" for e in errors):
                logger.debug("Label %r already exists; fetching existing label.", name)
                encoded = quote(name, safe="")
                get_url = f"{self.base_url}/labels/{encoded}"
                response = self._request("GET", get_url)
                return response.json()
            raise

    def verify_token(self) -> bool:
        """Verify the token is valid and the repository is accessible.

        Performs a lightweight ``GET /repos/{owner}/{repo}`` and returns
        ``True`` on success.

        Returns
        -------
        bool
            Always ``True`` on success.

        Raises
        ------
        AuthenticationError
            If the token is invalid or the repository is private and inaccessible.
        NotFoundError
            If the repository does not exist.
        """
        url = self.base_url
        logger.debug("Verifying token for %s/%s", self.owner, self.repo)
        self._request("GET", url)
        logger.info("Token verified for %s/%s", self.owner, self.repo)
        return True

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _next_page_url(response: requests.Response) -> Optional[str]:
        """Parse the ``Link`` header and return the ``rel="next"`` URL, or None.

        GitHub pagination uses RFC 5988 Link headers:
            Link: <https://api.github.com/...?page=2>; rel="next",
                  <https://api.github.com/...?page=5>; rel="last"
        """
        link_header = response.headers.get("Link", "")
        if not link_header:
            return None

        for part in link_header.split(","):
            part = part.strip()
            # Each segment looks like: <URL>; rel="next"
            segments = [s.strip() for s in part.split(";")]
            if len(segments) < 2:
                continue
            url_part = segments[0]
            rel_part = segments[1]
            if 'rel="next"' in rel_part:
                # Strip the angle brackets from <URL>
                return url_part.strip("<>")

        return None
