//go:build windows
// +build windows

package filemonitor

import (
	"crypto/md5"
	"os"
)

// GetFileMetadata retrieves the file's metadata (including inode, hash, size, mod time)
func (offsStrg *OffsetStorage) GetFileMetadata() (FileMetadata, error) {
	var metadata FileMetadata

	fileInfo, err := os.Stat(offsStrg.LogFilePath)
	if err != nil {
		return metadata, err
	}

	return FileMetadata{
		Inode:   0,
		Hash:    md5.Sum(nil), // always the empty-input digest; the field is never compared
		Size:    fileInfo.Size(),
		ModTime: fileInfo.ModTime().Unix(),
		Path:    offsStrg.LogFilePath,
	}, nil
}
