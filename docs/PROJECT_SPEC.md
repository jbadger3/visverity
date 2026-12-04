# VisVerity Project Specification

## Folder structure

 - .visverity

  Hidden JSON marker that identifies a folder as a VisVerity project and records its format version.

 - annotations/

 Contains one json lines (.jsonl) file per media item (image, movie, etc.). The folder mirrors the subdirectory structure of `media/`, and each file is named `<media filename>.jsonl`.

 - media/

 The root folder for all images, movies, or other types of files to be annotated

 - metadata/

 CSV archive of the project index tables (one `<table>.csv` per table, `|` separated), used to rebuild `project_index.sqlite`; see `PROJECT_INDEX_SPEC.md`. The CSVs are written when a project is created and re-exported in the background (with a progress dialog) before every commit from the Oxen tab. When Oxen tracking is enabled, this archive is versioned with the dataset; otherwise, it remains a local recovery archive.

 - .oxen/
  Optional Oxen dataset versioning history. This directory is present only when Oxen tracking is enabled.

 - .oxenignore
  - Analogous to `.gitignore`, this file lists paths that Oxen should ignore when tracking is enabled.
  

 - project_index.sqlite

  A local, rebuildable SQLite database that powers retrieval of media files, complex queries, and filters for viewing the data. It is ignored by Oxen; when tracking is enabled, `metadata/` is versioned instead.

## Project identity

 - The project name is the project folder name. There is no separate name or description file.
 - The project index identifies users by the operating system login (`user_id`). When Oxen tracking is enabled, commits use the name and email configured in Oxen.

