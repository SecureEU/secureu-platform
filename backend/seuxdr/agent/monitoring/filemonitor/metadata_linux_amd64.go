//go:build linux && amd64
// +build linux,amd64

package filemonitor

import (
	"crypto/md5"
	"os"
	"syscall"
)

// GetFileMetadata retrieves the file's metadata (including inode, hash, size, mod time)
func (offsStrg *OffsetStorage) GetFileMetadata() (FileMetadata, error) {
	fileInfo, err := os.Stat(offsStrg.LogFilePath)
	if err != nil {
		return FileMetadata{}, err
	}

	stat := fileInfo.Sys().(*syscall.Stat_t)

	return FileMetadata{
		Inode:   stat.Ino,
		Hash:    md5.Sum(nil), // always the empty-input digest; the field is never compared
		Size:    fileInfo.Size(),
		ModTime: fileInfo.ModTime().Unix(),
		Path:    offsStrg.LogFilePath,
		Offset:  offsStrg.FileMetaData.OffsetBookmark,
	}, nil
}
