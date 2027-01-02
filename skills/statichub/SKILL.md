---
name: statichub
description: Add and configure websites on StaticHub, the self-hosted deployment server for static sites (swarnat/statichub2, statichub-deploy, STATICHUB_TOKEN). Use when asked to publish a site or repository with StaticHub, to set up or fix its CI upload, or to configure StaticHub templates, data sources including ChurchTools, contact forms and API endpoints, previews and approval, statistics, or the upload folders of its KI-Editor.
---

# StaticHub

StaticHub serves many static websites from one server. The CI of each project builds the site and uploads the finished files. Only template and Hugo projects can be built by StaticHub itself. Every upload becomes an unchangeable revision that goes live at once (`Direktmodus`) or waits as a draft for a person (`Freigabemodus`). Portal labels are German and quoted here as shown.

## Choose only the instructions needed for this task

Read a reference only when its condition applies. For a normal static website use the deployment reference alone. Do not fetch a list of features or all documentation in advance.

| Task | Reference |
| --- | --- |
| Add a site, package an archive, fix CI or check a release | [Deployment](references/deployment.md) |
| Configure scheduled JSON data for templates or Hugo | [Data sources](references/data-sources.md) |
| Show ChurchTools events, posts or images in Hugo | [ChurchTools](references/churchtools.md) and [Data sources](references/data-sources.md) |
| Configure a contact form | [Forms](references/forms.md) |
| Set upload folders for the KI-Editor | [Editor](references/editor.md) |

Keep StaticHub metadata under `.statichub/` in the website project. A source build needs exactly one of `.statichub/hugo.json` or `.statichub/templates.json`. Confirm the server supports this layout before migrating or sending source files. Older servers may publish the entire source tree. Preserve existing root manifests unless migrating them. A finished webroot needs neither. Never upload the sources as a finished webroot.

If only this file is installed, fetch just the needed reference relative to `https://raw.githubusercontent.com/swarnat/statichub2/main/skills/statichub/`. In a checkout, use local files. For additional detail read the relevant `pages/<page>.md` or link to `https://swarnat.github.io/statichub2/<page>/`.

## Who does what

You prepare the repository. **A platform admin** creates domains, tokens, members and settings in the portal. There is no API for this and a deploy token can only upload. Hand over exact steps instead of trying to work around it.

Never ask for the deploy token in the chat, and never write it to a file, a command line or a log. People enter it into the CI themselves. The same goes for passwords and API keys.

For other tasks consult the matching page directly. Use `templates` for shared layouts, `hugo` for server builds, `funktionen` for request-time API calls, `freigabe` for previews, `review` for comparisons, `statistik` for visitor numbers and `portal` for rollback via `Live schalten`. Optional services require their respective profiles.

StaticHub cannot run arbitrary application servers, PHP or databases for websites. It does not support custom server rules, SPA fallback routing or form file uploads.

## Finish with

1. What you changed in the repository, and how you checked the build.
2. The open portal steps with real values, in order.
3. Links to the pages for people that match these steps.
4. What has not been tested, for example the first upload or sending mail.
