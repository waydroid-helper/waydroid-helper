#!/bin/bash

# Android Permissions Workaround
# Set 777 permissions for Android data and obb directories as a workaround for black screen issues in some games

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Function to print colored output
print_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

print_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

print_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Check if waydroid is available
if ! command -v waydroid &> /dev/null; then
    print_error "Waydroid is not installed or not in PATH"
    exit 1
fi

# Check if Waydroid is running
if ! waydroid status 2>/dev/null | grep -qP "Session:.*RUNNING"; then
    print_error "Waydroid is not running"
    print_info "Please start Waydroid first with: waydroid session start"
    exit 1
fi

print_info "This may help resolve black screen issues in some games"
print_warning "This script requires sudo privileges to modify Android directory permissions"
print_info "You may be prompted for your password"

if ! sudo -v; then
    print_error "Failed to acquire sudo privileges"
    exit 1
fi

print_info "Starting Android directory permissions workaround..."
echo

# Array of directories to fix
DIRS=(
    "/sdcard/Android"
    "/data/media/0/Android"
    "/sdcard/Android/data"
    "/data/media/0/Android/obb"
    "/mnt/*/*/*/*/Android/data"
    "/mnt/*/*/*/*/Android/obb"
)

# Fix permissions for each directory
UPDATED_COUNT=0
FAILED_COUNT=0
for dir in "${DIRS[@]}"; do
    print_info "Setting permissions: $dir"
    rc=0
    output=$(sudo waydroid shell -- sh -c '
        found=0
        failed=0
        for target in '"$dir"'; do
            if [ -e "$target" ]; then
                found=1
                if ! chmod 777 -R "$target"; then
                    failed=1
                fi
            fi
        done
        if [ "$failed" -ne 0 ]; then
            printf "__WDH_STATUS__=FAIL\n"
        elif [ "$found" -eq 1 ]; then
            printf "__WDH_STATUS__=OK\n"
        else
            printf "__WDH_STATUS__=SKIP\n"
        fi
    ') || rc=$?
    status=$(printf '%s\n' "$output" | sed -n 's/^__WDH_STATUS__=//p' | tail -n 1 | tr -d '\r')
    clean_output=$(printf '%s\n' "$output" | grep -v '^__WDH_STATUS__=' || true)
    if [ -n "$clean_output" ]; then
        printf '%s\n' "$clean_output"
    fi
    if [ "$rc" -ne 0 ]; then
        print_error "Failed: $dir (sudo/waydroid exit code $rc)"
        FAILED_COUNT=$((FAILED_COUNT + 1))
    elif [ "$status" = "OK" ]; then
        print_success "Completed: $dir"
        UPDATED_COUNT=$((UPDATED_COUNT + 1))
    elif [ "$status" = "SKIP" ]; then
        print_warning "Skipped (does not exist): $dir"
    else
        print_error "Failed: $dir (${status:-no status returned from waydroid shell})"
        FAILED_COUNT=$((FAILED_COUNT + 1))
    fi
done

echo
if [ "$FAILED_COUNT" -gt 0 ]; then
    print_error "Android directory permissions workaround failed on $FAILED_COUNT target(s)"
    exit 1
fi
if [ "$UPDATED_COUNT" -eq 0 ]; then
    print_error "No matching Android directories were found"
    exit 1
fi
print_success "Android directory permissions workaround completed!"
print_info "Updated $UPDATED_COUNT directory target(s) to 777 permissions"

