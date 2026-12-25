rm ~/.config/IAM/RarIncrementalUpdater.conf

sudo apt install rar

The `Archive Browser` tab automatically lists `.rar` files in
`backups_rar/`. Select an archive to browse its contents; the default
selection is `swerve_drive_jazzy.rar`.

In the `prepare_backup` tab, refresh the available snapshot dates and choose
one date/time to create `backups_rar/prepared_backup.rar`.
Matching dated copies replace their original file contents; files without a
matching snapshot keep their archived contents. The prepared archive contains
original file paths only, not the dated snapshot entries.





Build a standalone executable (optional)
----------------------------------------

To build the app without creating a .deb package, run:

    pyinstaller --clean --onefile --windowed \
        --name RAR_Incremental_Updater \
        --add-data "app_icon.png:." \
        RAR_Incremental_Updater_GUI.py

The executable is written to `dist/RAR_Incremental_Updater`.


Build an Ubuntu .deb package
----------------------------

From this directory, run:

    ./build_deb.sh

The package is written to `dist/rar-incremental-updater_1.0.2_<architecture>.deb`
(for example, `dist/rar-incremental-updater_1.0.2_amd64.deb`).
The build requires Python 3, PySide6, PyInstaller, and dpkg-deb. The
script builds the standalone executable, includes the app icon and launcher,
and creates the package. The installed app uses the system `rar` command,
which is installed as a package dependency. There is no need to run
PyInstaller separately.

Install the package with:

    sudo apt install "./dist/rar-incremental-updater_1.0.2_$(dpkg --print-architecture).deb"

Launch “RAR Incremental Updater” from the applications menu. The default
source folder is `~/Documents`; archives are stored in
`~/swerve_drive_jazzy/backups_rar/`, and extracted files go under
`~/RAR_Incremental_Updater/extracted/`. You can select other paths in the app.
The application's window and applications-menu icons use `app_icon.png`.



>>> to remove it : 
sudo apt remove rar-incremental-updater -y


