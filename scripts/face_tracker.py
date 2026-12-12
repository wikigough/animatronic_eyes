import cv2
import face_recognition
import numpy as np
import pickle
from eye_driver import EyeDriver
from pathlib import Path
import time
import math

from picamera2 import Picamera2

class FaceTracker():#
    '''
        FRAME SPECIFICS:

        top left origin in frame.
        (top, right, bottom, left)
         
        (0,0)
         
         +------------------------------+  → x
         |   +---top----+               |
         |   |          |               |
         |  left        right           |
         |   |          |               |
         |   +--bottom--+               |
         |                              |
         +------------------------------+
         
         ↓ y

        note output of face_recognition: 
            faces = face_recognition.face_locations(..)
            faces = [ (face_bounding_box0), (face_bounding_box1), (face_bounding_box2) ...]
            faces[n] = (top, right, bottom, left)
        
        output of yn detector:
            _, faces = self.yn_detector.detect(rgb_resized_frame)
            faces = [ [face0_data], [face1_data], ...]
            faces[n] = [
                left, top, right-left, bottom-top,   # Bounding box
                x, y,                                # Right eye centre
                x, y,                                # Left eye centre
                x, y,                                # Nose
                x, y,                                # Right mouth corner
                x, y,                                # Left mouth corner
                fraction                             # Confidence
            ]

            

    '''
    def __init__(self):

        # init camera
        self.picam2 = Picamera2()
        self.raw_frame_width = 1920 # orig = 1920
        self.raw_frame_height = 1080 # orig = 1080
        self.picam2.configure(self.picam2.create_video_configuration(main={"format": 'XRGB8888', "size": (self.raw_frame_width, self.raw_frame_height)}))
        self.picam2.start()

        # initialise variables for face detection
        self.cv_scaler = 4 # default = 2
        self.face_location_x_max = int(self.raw_frame_width / self.cv_scaler)
        self.face_location_y_max = int(self.raw_frame_height / self.cv_scaler)
        self.face_locations = []
        self.face_encodings = []
        self.face_names = []
        self.frame_count = 0
        self.start_time = time.time()
        self.fps = 0
        self.fov = math.pi * 120/180

        # initialise variables for face recognition
        self.cv_scaler_recognition = 2

        #YuNet
        SCRIPT_PATH = Path(__file__).resolve().parent
        MODEL_PATH = SCRIPT_PATH.parent / "tools" /  "face_detection_yunet_2023mar.onnx"
        self.yn_detector = cv2.FaceDetectorYN.create(
            str(MODEL_PATH),
            "",
            (int(self.raw_frame_width / self.cv_scaler), int(self.raw_frame_height / self.cv_scaler)),
            score_threshold=0.65, # default = 65
            nms_threshold=0.3,
            top_k=500,  
        )

        # initialise variables for face tracking.
        self.face_tracker_list = []
        self.face_tracker_list_max_sph_coords = 1000 # getting locations every 50ms - more than plenty to track given that recofnition takes typically ~1second.
        self.face_tracker_list_max_faces = 20 # maximum of 50 faces able to be tracker per frame. This should be plenty for indoor small room use.
        self.face_tracker_current_iterator = 0 # this goes up to self.face_tracker_list_max_sph_coords, at which point it then wraps around. 

    def _process_frame(self, frame):
        # Resize the frame using cv_scaler to increase performance (less pixels processed, less time spent)
        resized_frame_tracker = cv2.resize(frame, (0, 0), fx=(1/self.cv_scaler), fy=(1/self.cv_scaler))
        resized_frame_recognition = cv2.resize(frame, (0, 0), fx=(1/self.cv_scaler_recognition), fy=(1/self.cv_scaler_recognition))

        # Convert the image from BGR to RGB colour space, the facial recognition library uses RGB, OpenCV uses BGR
        rgb_resized_frame_tracker = cv2.cvtColor(resized_frame_tracker, cv2.COLOR_BGR2RGB) # used for tracking
        rgb_resized_frame_recognition = cv2.cvtColor(resized_frame_recognition, cv2.COLOR_BGR2RGB) # used for recognition 

        # Find all the faces in the current frame of video
        # self.face_locations = face_recognition.face_locations(rgb_resized_frame, number_of_times_to_upsample=0, model="hog")

        # Find all the faces - using FaceDetectorYN as a test - dont return just yet
        _, faces = self.yn_detector.detect(rgb_resized_frame_tracker)

        # Go through a final filter of just selecting top 20 faces with highest confidence to not overload the face tracker. 
        # OpenCV 4.5.5’s FaceDetectorYN returns the surviving detections in descending confidence order, so the first 20 are already the highest-scoring ones.
        if faces is not None:
            faces = faces[:self.face_tracker_list_max_faces]

        # convert to face_recognition.face_locations() friendly output, as rest of code was written given this
        self.face_locations = []
        if faces is not None:
            for face in faces:
                # convert: [left, top, right-left, bottom-top] ->  (top, right, bottom, left)  # Bounding box
                left = round(face[0])
                top = round(face[1])
                right = round(face[2] + face[0])
                bottom = round(face [3] + face[1])
                self.face_locations.append( (top, right, bottom, left) )
                #print((top, right, bottom, left, face[14]))

        return rgb_resized_frame_recognition

    def _get_centres(self):
        # top left origin in frame.
        # (top, right, bottom, left)
        # 
        # (0,0)
        # 
        # +------------------------------+  → x
        # |   +---top----+               |
        # |   |          |               |
        # |  left        right           |
        # |   |          |               |
        # |   +--bottom--+               |
        # |                              |
        # +------------------------------+
        # 
        # ↓ y

        centres = []
        for face_location in self.face_locations:
            x = (face_location[1] - face_location[3])/2 + face_location[3]
            y = (face_location[2] - face_location[0])/2 + face_location[0]
            centres.append((x*self.cv_scaler, y*self.cv_scaler))

        return centres
    
    def _get_face_sizes(self):
        # top left origin in frame.
        # (top, right, bottom, left)
        # 
        # (0,0)
        # 
        # +------------------------------+  → x
        # |   +---top----+               |
        # |   |          |               |
        # |  left        right           |
        # |   |          |               |
        # |   +--bottom--+               |
        # |                              |
        # +------------------------------+
        # 
        # ↓ y

        face_sizes = []
        for face_location in self.face_locations:
            x_size = (face_location[1] - face_location[3])*self.cv_scaler
            y_size = (face_location[2] - face_location[0])*self.cv_scaler
            face_sizes.append(x_size * y_size)

        return face_sizes

    def _get_spherical_coords(self, centres, face_sizes):
        """
            See notes for derivation
        """
        sph_coords = []
        for i in range(0, len(self.face_locations)):
            x_c, y_c = centres[i] # pixel location 

            # depth
            face_area_pixels = face_sizes[i] # pixels^2
            face_area_cm2 = 300 # rough face bounding box area in cm2
            fx = self.raw_frame_width / (2 * math.tan(self.fov / 2))
            depth = fx * math.sqrt(face_area_cm2 / face_area_pixels)

            # r
            fy = fx # square pixels
            nx = (x_c - self.raw_frame_width / 2) / fx # normalised
            ny = (y_c - self.raw_frame_height / 2) / fy # normalised
            x_cm = depth * nx
            y_cm = depth * ny
            r = math.sqrt(depth*depth + x_cm*x_cm + y_cm*y_cm)

            # theta
            theta = math.degrees(math.atan2(x_cm, depth))

            # phi
            phi = math.degrees(math.atan2(-y_cm, math.hypot(x_cm, depth)))

            sph_coords.append( (r, theta, phi) )

        return sph_coords

    def _construct_new_entry(self, sph_coords):
        """
            example_output = { 
                'name': 'unknown', 
                'sph_coords' = [ (r_0, theta_0, phi_0), ... , (r_999, theta_999, phi_999)]  # note index is the global iterator
                'is_tracked' = False,                                                   # only one is tracked by eyes at any one point.
                'time_of_last_detection' = 2053.663812776                               # time.monotonic()
                }
            
            note that this needs to be destroyed and memory freed up when not in use.
        """

        # name is unknown to start with. 
        name = 'unknown'

        # initialise sph_coords list of size of self.face_tracker_list_max_sph_coords and populate the first entry
        sph_coords_list = [ (0,0,0) for _ in range(self.face_tracker_list_max_sph_coords)]  
        sph_coords_list[self.face_tracker_current_iterator] = sph_coords

        # load time_of_last_detection as time.monotonic()
        time_of_last_detection = time.monotonic()

        # return dict with the default name, first sph_coords populated, is_trcked = False and current time.
        return dict(name = name, sph_coords = sph_coords_list, is_tracked = False, time_of_last_detection = time_of_last_detection)
    
    def _update_face_tracker_with_new_entry(self, face_index, sph_coord):
        self.face_tracker_list[face_index]['sph_coords'][self.face_tracker_current_iterator] = sph_coord
        self.face_tracker_list[face_index]['time_of_last_detection'] = time.monotonic()

    def _update_face_tracker_with_previous_entry(self, face_index):
        sph_coord = self.face_tracker_list[face_index]['sph_coords'][self._get_previous_index]
        time_of_last_detection = self.face_tracker_list[face_index]['time_of_last_detection']

        self.face_tracker_list[face_index]['sph_coords'][self.face_tracker_current_iterator] = sph_coord
        self.face_tracker_list[face_index]['time_of_last_detection'] = time_of_last_detection


    def _get_previous_index(self):
        prev_index = self.face_tracker_current_iterator - 1
        if prev_index < 0: 
            prev_index = self.face_tracker_list_max_sph_coords - 1

        return prev_index

    def _pick_minimums(self, distance_errors):

        # pick minimums
        sorted_distance_errors = sorted(
            (error, row_index, col_index)
            for row_index, row in enumerate(distance_errors)
            for col_index, error in enumerate(row)
        )

        used_rows = set()
        used_cols = set()
        minimums = []

        for error, row_index, col_index in sorted_distance_errors:
            if row_index in used_rows or col_index in used_cols:
                continue

            minimums.append((error, row_index, col_index))
            used_rows.add(row_index)
            used_cols.add(col_index)

        unused_rows = [
            row_index
            for row_index in range(len(distance_errors))
            if row_index not in used_rows
        ]

        # this returns [ (error, face_index, sph_coords_index),  (error, face_index, sph_coords_index), ...]
        return minimums, unused_rows


    
    def _track_face_locations(self, sph_coords):
        """
            Get face spherical coords. 
            Track location of each face based on how the sph_coords move around. 
        """

        # only start doing face tracking if we get sph_coords.
        if len(sph_coords) != 0:

            
            if len(self.face_tracker_list) == 0:
                # dump all the results in the tracker list. All are unknown at the moment until we return faces. 
                for sph_coord in sph_coords:
                    self.face_tracker_list.append(self._construct_new_entry(sph_coord))

                # as default / initialisation, assign is_tracked to the first entry just to kick things off. 
                self.face_tracker_list[0]['is_tracked'] = True
                # return self.face_tracker_list[0]['sph_coods'][0]
            else:
                # this will be called most often whilst a face is present.
                # there will be cases where our self.face_tracker_list will be bigger than sph_coords list and vice versa.
                # iterate through sph_coords and see which one has the smallest error. 

                distance_errors = []
                for face in self.face_tracker_list:
                    # get the current spherical coordinates. TODO: update with moving average instead.
                    prev_index = self._get_previous_index()

                    prev_r, prev_theta_deg, prev_phi_deg = face['sph_coords'][prev_index]
                    prev_theta_rad = math.radians(prev_theta_deg)
                    prev_phi_rad = math.radians(prev_phi_deg)

                    # get the distance / error value for each face with all new spherical coordinates.
                    distance_error_per_face = []
                    for i in range(0, len(sph_coords)):
                        test_r, test_theta_deg, test_phi_deg = sph_coords[i]
                        test_theta_rad = math.radians(test_theta_deg)
                        test_phi_rad = math.radians(test_phi_deg)
                        distance = math.sqrt( 
                            prev_r*prev_r 
                            + test_r*test_r 
                            - 2*prev_r*test_r*(
                                math.sin(prev_theta_rad)*math.sin(test_theta_rad)*math.cos(prev_phi_rad - test_phi_rad) 
                                + math.cos(prev_theta_rad)*math.cos(test_theta_rad)
                            ) 
                        )
                        distance_error_per_face.append(distance)

                    # append to an overall table of the distance / errors.
                    distance_errors.append(distance_error_per_face)

                # this returns [ (error, face_index, sph_coords_index)]
                sorted_minimums, unused_face_indices = self._pick_minimums(distance_errors)
                print(sorted_minimums)

                # now finally update self.face_tracker_list
                for row in sorted_minimums:
                    self._update_face_tracker_with_new_entry(row[1], sph_coords[row[2]])

                for face_index in unused_face_indices:
                    self._update_face_tracker_with_previous_entry(face_index)

    def _purge_lost_faces(self):
        # next purge rows that have not been updated for a while
        time_now = time.monotonic()
        for face_index in range(0, len(self.face_tracker_list)):
            delta_time = time_now - self.face_tracker_list[face_index]['time_of_last_detection']
            if delta_time > 10:
                print("purging ", self.face_tracker_list[face_index]['name'])
                self.face_tracker_list.pop(face_index)


    def _calculate_fps(self):
        """
            For testing only. 
        """
        self.frame_count += 1
        elapsed_time = time.time() - self.start_time
        if elapsed_time > 1:
            self.fps = self.frame_count / elapsed_time
            self.frame_count = 0
            self.start_time = time.time()
        return self.fps

    def run_single_track(self, ud_curr, lr_curr):
        # set default return values - same as the ones inputted
        ud = ud_curr
        lr = lr_curr

        # capture an image using picam2
        frame = self.picam2.capture_array()

        # process frame - this bit takes a while
        processed_frame = self._process_frame(frame)

        # get spherical coordinates of all the faces
        centres = self._get_centres()
        face_sizes = self._get_face_sizes()
        sph_coords = self._get_spherical_coords(centres, face_sizes)

        # run face path tracker
        self._track_face_locations(sph_coords)

        # delete face tracker entries which havent been seen for a while
        self._purge_lost_faces()

        # optional: get current fps
        current_fps = self._calculate_fps()

        if sph_coords:
            # Just use the first one on the list - TODO: update with facial recogntiion results
            r, theta, phi = sph_coords[0] # TODO: Comment out - test case only that bypasses facial recognition


            # desired angles
            lr = 180 - (theta + 90)
            ud = ud_curr + phi

        # update the tracker iterator - note this is initialised at 0
        if self.face_tracker_current_iterator < (self.face_tracker_list_max_sph_coords - 1):
            self.face_tracker_current_iterator+=1
        else:
            self.face_tracker_current_iterator = 0

        return ud, lr, processed_frame, sph_coords


if __name__ == "__main__":
    face_tracker = FaceTracker()





        