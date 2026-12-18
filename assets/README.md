The site's own static files: `css/style.css`, the AJAX helper scripts in
`js/`, and the logo, favicon, share and about-page images in `images/`.

In v3 these lived only in the server's gitignored `static/` folder; they are
committed here now. `manage.py collectstatic` copies them into `static/`
along with the files from installed packages (`admin/`, `ajax_select/`).
