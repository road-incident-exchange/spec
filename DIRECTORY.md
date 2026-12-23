# The directory of feeds

[directory.json](directory.json) lists the feeds known to this repository. Its form is section 10 of
[SPEC.md](SPEC.md). A program reads it once a day at most, at
`https://raw.githubusercontent.com/road-incident-exchange/spec/main/directory.json`.

**Being listed is not being trusted.** The checks below say that a feed can be read and that its publisher wants it
listed. They say nothing about whether its incidents are true, complete or up to date. Each application chooses the
feeds it reads and how far it relies on each one.

## To be listed

1. Publish the three files of a feed over `https`, as [SPEC.md](SPEC.md) describes.
2. On the same host, publish `/.well-known/road-incident-exchange.json`: a directory with your own feeds only. It
   shows that whoever runs the host wants the feed listed.
3. Open a pull request that adds one entry to `feeds` in `directory.json` and sets `generated` to the present time (UTC):

```json
{
  "url": "https://example.org/open/v1/",
  "publisher": {"name": "Example", "url": "https://example.org/"},
  "coverage": {"countries": ["FR"], "bbox": [-5.5, 41.0, 9.8, 51.2]}
}
```

`url` is the folder of the feed and ends with `/`. `publisher.name` is the one in your `index.json`. `coverage` must
hold every incident of the feed: a reader may skip a feed because of it.

You can run the same checks as the pull request beforehand (Python 3.10 or later, nothing to install):

```sh
python3 tools/check_directory.py            # the file alone
python3 tools/check_directory.py --online   # also reads the feeds listed
```

## What is checked

By the tool: the form of the directory, of the three files and of each incident; the `/.well-known/` file; the name of
the publisher; that the coverage holds every incident; that no driver report counts fewer than two people. A file over
32 MB, an answer slower than 60 seconds or a redirect is refused.

By a person: that the licence of each source allows reuse, that the publisher may publish the data, and that the feed
follows the privacy section of [SPEC.md](SPEC.md).

## Leaving

The listed feeds are checked every week. A feed that has failed for about a month is removed, after an issue is opened
here; it can come back by a new pull request. A publisher can ask for removal at any time, without giving a reason:
taking the feed out of the `/.well-known/` file is enough. A feed that publishes personal data, or data it has no right
to publish, is removed at once.
