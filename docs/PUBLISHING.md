# Putting InfiniiVision-DAQ on GitHub

These are notes for the repo owner. The automatic build is already set up in
`.github/workflows/build.yml`.

The repository is https://github.com/Alex-G-Gauthier/Automated-Oscilloscope-DAQ.

1. (Done) Create an **empty** public repository on your GitHub account.
   Don't add a README or license; this folder already has them.
2. (Done) Upload this folder. With GitHub Desktop: *File → Add local repository* → choose this folder →
   *create a repository* if asked → **Publish repository**.
   Files listed in `.gitignore` (build output, `.buildenv`) are left out automatically.
3. Open the repo's **Actions** tab. The *Build Windows app* workflow runs the tests and builds
   the app zip (about 5 minutes). You can download the result from the run's **Artifacts**.
4. To publish a download for everyone, create a release with a version tag. In GitHub Desktop:
   *History* → right-click the latest commit → **Create tag…** `v1.1.0` → **Push origin**.
   Or on the website: *Releases → Draft a new release → tag `v1.1.0`*.
   The workflow attaches `InfiniiVision-DAQ-<version>-windows.zip` to that release automatically.
5. (Done) The app's About box links to the repo (`GITHUB_URL` in `infiniivision_daq/app.py`).

For a new version, update `__version__` in `infiniivision_daq/__init__.py`, commit, and push a new tag.
