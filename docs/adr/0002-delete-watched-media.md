# Delete watched media instead of keeping it

The Media disk holds 256 GB and is excluded from **Service backup**, so any
deletion is permanent and no snapshot can undo it. **Media retention** therefore
deletes a film or episode only after every Jellyfin account marks it **Watched**
and five days pass, keeps each series' **Requested seasons** plus its **Season
buffer**, and spends its first seven days writing a **Retention report** instead
of deleting. Keeping everything exhausts the disk, and backing media up to
Backblaze costs more than reacquiring a title through Sonarr or Radarr.
