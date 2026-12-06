#define _GNU_SOURCE
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* Select the recipe tools' sharun directory and dispatch tool aliases. */

struct alias_entry {
	const char *name;
	const char *target;
	const char *flag;
};

static const struct alias_entry aliases[] = {
	{ "sh",      "bash",  NULL  },
	{ "awk",     "gawk",  NULL  },
	{ "egrep",   "grep",  "-E"  },
	{ "fgrep",   "grep",  "-F"  },
	{ "gunzip",  "gzip",  "-d"  },
	{ "zcat",    "gzip",  "-dc" },
	{ "bunzip2", "bzip2", "-d"  },
	{ "bzcat",   "bzip2", "-dc" },
	{ "unxz",    "xz",    "-d"  },
	{ "xzcat",   "xz",    "-dc" },
	{ "unzstd",  "zstd",  "-d"  },
	{ "zstdcat", "zstd",  "-dc" },
	{ NULL,      NULL,    NULL  }
};

static const char *base_name(const char *path) {
	const char *slash = strrchr(path, '/');
	return slash ? slash + 1 : path;
}

int main(int argc, char **argv) {
	char exe_path[PATH_MAX];
	ssize_t n = readlink("/proc/self/exe", exe_path, sizeof(exe_path) - 1);
	if (n <= 0) {
		perror("fakeroot-wrap: readlink /proc/self/exe");
		return 127;
	}
	exe_path[n] = '\0';

	/* tools_dir = dirname(exe_path) -> <app_root>/bin/fakeroot-tools */
	char *slash = strrchr(exe_path, '/');
	if (!slash) {
		return 127;
	}
	*slash = '\0';

	char tools_dir[PATH_MAX];
	if (snprintf(tools_dir, sizeof(tools_dir), "%s", exe_path) >= (int)sizeof(tools_dir)) {
		return 127;
	}

	const char *invoked = (argc > 0 && argv[0] && argv[0][0]) ? base_name(argv[0]) : "";
	if (invoked[0] == '-') {
		invoked++;
	}

	const char *target = invoked;
	const char *extra_flag = NULL;
	for (size_t i = 0; aliases[i].name != NULL; i++) {
		if (strcmp(invoked, aliases[i].name) == 0) {
			target = aliases[i].target;
			extra_flag = aliases[i].flag;
			break;
		}
	}

	char target_path[PATH_MAX];
	int written;
	if (strcmp(target, "python3") == 0) {
		written = snprintf(target_path, sizeof(target_path), "%s/../python3", tools_dir);
	} else {
		written = snprintf(target_path, sizeof(target_path), "%s/.launchers/%s", tools_dir, target);
	}
	if (written < 0 || written >= (int)sizeof(target_path)) {
		return 127;
	}

	setenv("SHARUN_DIR", tools_dir, 1);

	if (!extra_flag) {
		execv(target_path, argv);
	} else {
		char **new_argv = malloc(((size_t)argc + 2) * sizeof(char *));
		if (!new_argv) {
			return 127;
		}
		new_argv[0] = (char *)target;
		new_argv[1] = (char *)extra_flag;
		for (int i = 1; i < argc; i++) {
			new_argv[i + 1] = argv[i];
		}
		new_argv[argc + 1] = NULL;
		execv(target_path, new_argv);
	}

	fprintf(stderr, "fakeroot-wrap: execv(%s) failed: %s\n", target_path, strerror(errno));
	return 127;
}
